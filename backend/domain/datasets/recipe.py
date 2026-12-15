"""A dataset recipe, checked and expanded for the recording (pure).

The editor (and the agent) write a simple recipe (``api.schemas.DatasetRecipe``):
capture ``groups`` (``domain.datasets.groups``; an older recipe's ``capture``
points become groups), what runs the whole time (``background``), the
``steps`` in order, an ordered list of ``labels`` (higher wins), a
``default_label`` for what nothing explains, ``rules`` for traffic no step
starts, and ``options``.

``expand`` checks it against the deployed lab and writes it in the form the
recording and the build use (saved as the recording's ``recipe.json``):
blocks with timing (``domain.datasets.schedule``), labeling and outputs.

- Background items run from the start until the recording ends: ``repeat``
  (a loop), ``run`` (a command kept running), ``traffic`` (iperf3). On a
  ``group`` they run on every member (a ``group`` block: one detached command
  per member, ``group_command``); ``{to}`` in the command is an address of the
  ``to_group``'s members, each member cycling through its own seeded order,
  and repeats start spread over their first interval. A traffic item on a
  group is an iperf3 pattern from its members to the ``to_group``'s.
- Steps run one after another once the background has started: a command
  until it finishes (or at most ``seconds``), a ``wait`` of ``seconds``.
- A step's traffic is what its node starts while it runs, what a host it
  reaches over ssh starts (``ssh_targets``), and what ``also_from`` starts.

Traffic items are planned by the service (``traffic.plan_flows``), which
fills their ``planned_flows`` and ``nodes``.
"""

from __future__ import annotations

import random
import re
import shlex
from collections.abc import Callable
from typing import Any

from domain.datasets import groups as groups_mod
from domain.datasets.schedule import BlockTiming, TimelineError, validate
from domain.topology import iter_containers as _iter_containers

DEFAULT_LABEL = "unlabeled"
MAX_DESTINATIONS = 32  # addresses one member cycles through ({to})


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


def group_command(block: dict[str, Any], index: int) -> str:
    """The command member ``index`` of a ``group`` block runs (deterministic:
    the block's seed picks its start offset and its order of destinations)."""
    rng = random.Random(f"{block['seed']}:{index}")
    node = block["members"][index]
    dests = [ip for n, ip in block.get("dest_ips") or [] if n != node]
    rng.shuffle(dests)
    dests = dests[:MAX_DESTINATIONS]
    body = str(block["template"]).replace("{to}", "${to}")
    every = float(block.get("every_s") or 2.0)
    if block["run_kind"] == "repeat":
        offset = f"sleep {rng.uniform(0, every):.2f}; "
        if dests:
            return (
                f'set -- {" ".join(dests)}; {offset}while :; do for to in "$@"; do '
                f"( {body} ); sleep {_seconds(every)}; done; done"
            )
        return f"{offset}while :; do ( {body} ); sleep {_seconds(every)}; done"
    return f"to={dests[0]}; {body}" if dests else body


def capture_groups(
    raw: dict[str, Any], data: dict[str, Any], devs: dict[str, groups_mod.Device]
) -> list[dict[str, Any]]:
    """The capture groups, checked, with their members (an older recipe's
    capture points as groups) and a folder name each."""
    source = list(raw.get("groups") or []) or groups_mod.from_capture(raw.get("capture") or [])
    out: list[dict[str, Any]] = []
    ids: set[str] = set()
    folders: set[str] = set()
    for i, g in enumerate(source):
        name = str(g.get("name") or "").strip() or f"Group {i + 1}"
        gid = str(g.get("id") or "").strip() or f"g{i + 1}"
        if gid in ids:
            raise RecipeError(f"Two groups have the id {gid!r}", "duplicate_group", group=gid)
        ids.add(gid)
        base = groups_mod.slug(name)
        folder, n = base, 2
        while folder in folders:
            folder, n = f"{base}-{n}", n + 1
        folders.add(folder)
        g = {**g, "id": gid, "name": name}
        try:
            groups_mod.check_refs(g, devs, data)
        except groups_mod.GroupError as exc:
            raise RecipeError(str(exc), exc.code, **exc.extra) from None
        spec = dict(g.get("members") or {})
        member_ids = groups_mod.members(g, devs, data)
        if not member_ids and not spec.get("links"):
            raise RecipeError(f"{name} has no devices", "empty_group", group=gid)
        flt = dict(g.get("filter") or {})
        out.append(
            {
                "id": gid,
                "name": name,
                "folder": folder,
                "color": str(g.get("color") or ""),
                "spec": spec,
                "members": member_ids,
                "links": list(spec.get("links") or []),
                "listen": "edge" if g.get("listen") == "edge" else "devices",
                "filter": flt,
                "display_filter": str(g.get("display_filter") or "").strip(),
                "snaplen": groups_mod.HEADERS_SNAPLEN if g.get("headers_only") else 0,
            }
        )
    if not out:
        raise RecipeError("Add a capture group", "no_groups")
    return out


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
    data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Check a recipe and expand it into blocks the recording plays.
    ``names``: node id → name (block names); ``resolve``: host (IP or name) →
    node id (a step's ssh targets); ``data``: the topology (groups)."""
    names = names or {}
    data = data or {}
    devs = groups_mod.devices(data)
    groups = capture_groups(raw, data, devs)
    by_group = {g["id"]: g for g in groups}
    home_ip = {
        str(c.get("id")): str(c.get("ip") or "").strip()
        for _, _, c in _iter_containers(data)
        if str(c.get("ip") or "").strip()
    }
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

    def group_of(gid: Any, what: str) -> dict[str, Any]:
        g = by_group.get(str(gid or ""))
        if g is None:
            raise RecipeError(f"{what} names no group {gid!r}", "unknown_group", group=gid)
        return g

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
        if item.get("group"):
            src = group_of(item["group"], what)
            dst = group_of(item["to_group"], what) if item.get("to_group") else None
            running = [n for n in src["members"] if n in deployed]
            if not running:
                raise RecipeError(
                    f"{what}: no device of {src['name']} is deployed", "node_not_deployed"
                )
            to_nodes = [n for n in dst["members"] if n in deployed] if dst else []
            if kind == "traffic":
                if not to_nodes:
                    raise RecipeError(f"{what}: pick the group it sends to", "empty_traffic")
                block(
                    id=bid[:40],
                    item_id=item.get("id"),
                    section="background",
                    kind="traffic",
                    name=f"Traffic {src['name']} → {dst['name']}",
                    timing=timing,
                    label=label,
                    flows=[],
                    patterns=[
                        {
                            "id": "p1",
                            "kind": "clients_to_servers",
                            "clients": running,
                            "servers": to_nodes,
                            "each": "one",
                            "protocol": item.get("protocol") or "tcp",
                            "bitrate": str(item.get("bitrate") or "1M"),
                        }
                    ],
                )
                continue
            if kind not in ("repeat", "run"):
                raise RecipeError(f"{what} has an unknown kind {kind!r}", "bad_kind")
            command = str(item.get("command") or "").strip()
            if not command:
                raise RecipeError(f"{what} has no command", "empty_command", item=item.get("id"))
            dest_ips = [[n, home_ip[n]] for n in to_nodes if n in home_ip]
            if "{to}" in command and not dest_ips:
                raise RecipeError(
                    f"{what}: {{to}} needs a group to send to, with addresses", "no_destinations"
                )
            every = float(item.get("every_s") or 2.0)
            prefix = (
                f"Every {_seconds(every)} s on {src['name']}"
                if kind == "repeat"
                else f"On {src['name']}"
            )
            block(
                id=bid[:40],
                item_id=item.get("id"),
                section="background",
                kind="group",
                run_kind=kind,
                name=f"{prefix}: {_short(command)}",
                timing=timing,
                label=label,
                group=src["id"],
                to_group=dst["id"] if dst else "",
                template=command,
                every_s=every,
                members=running,
                dest_ips=dest_ips,
                seed=f"{raw.get('id') or ''}:{item.get('id') or bid}",
                nodes=running,
                attribution={"targets": to_nodes if dst and dest_ips else []},
            )
            continue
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
        "chunk_s": max(int(float(options.get("chunk_minutes") or 30) * 60), 10),
        "groups": groups,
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
