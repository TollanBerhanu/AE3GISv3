"""A dataset recipe, checked and expanded for the recording (pure).

The editor (and the agent) write a simple recipe (``api.schemas.DatasetRecipe``):
capture ``groups`` (``domain.datasets.groups``; an older recipe's ``capture``
points become groups), a timeline of ``activity``, an ordered list of
``labels`` (higher wins), a ``default_label`` for what nothing explains,
``rules`` for traffic no activity starts, and ``options``.

``expand`` checks it against the deployed lab and writes it in the form the
recording and the build use (saved as the recording's ``recipe.json``):
blocks with timing (``domain.datasets.schedule``), labeling and outputs.

- Each activity item names devices as targets (``nodes``, capture ``groups``,
  ``subnets``; ``targets_resolver``). It starts ``after`` the previous item
  or ``with`` it, and stops when it exits (``done``), ``after`` some seconds
  (``for``) or at the ``end`` (``until_end``).
- A command on one device is a ``command`` block (a ``loop`` when it
  repeats); on several, or with ``{target}``, a ``group`` block: one detached
  command per device (``group_command``). ``{target}`` is a target's address:
  run once, the command runs once per target, in order; repeating, each
  device cycles through its own seeded order of them, starts spread over the
  first interval.
- Everyday traffic is one ``everyday`` item of the traffic run's own kind
  (``domain.traffic.everyday``), in a ``traffic`` block too.
- Traffic is an iperf3 pattern from its devices to its targets
  (``traffic.plan_flows`` fills ``planned_flows`` and ``nodes``); a wait is
  a ``wait`` block.
- An item's traffic is what its devices start while it runs, what a host it
  reaches over ssh starts (``ssh_targets``), and what its ``also`` devices
  start; its targets narrow it (the declared tier).

An older recipe's ``background`` (everything from the start to the end) and
``steps`` (one after another) are read as activity items (``activity_of``).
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
from domain.topology import iter_subnets

DEFAULT_LABEL = "unlabeled"
MAX_DESTINATIONS = 32  # addresses one member cycles through ({target})
# A command's placeholder for a target's address; ``{target}`` is its older name.
PLACEHOLDERS = ("{target}", "{to}")


def uses_target(command: str) -> bool:
    return any(p in command for p in PLACEHOLDERS)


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
    activities or rules but not listed join at the end."""
    names = [str(x.get("name") or "").strip() for x in raw.get("labels") or []]
    used = [str(x.get("label") or "").strip() for x in activity_of(raw)]
    used += [str(x.get("label") or "").strip() for x in (raw.get("rules") or [])]
    return list(dict.fromkeys(n for n in names + used if n))


def _has_targets(t: dict[str, Any] | None) -> bool:
    return bool(t) and any(t.get(k) for k in ("nodes", "groups", "subnets"))


TargetsOf = Callable[[dict[str, Any] | None, str], list[str]]


def _rules(raw: list[dict[str, Any]], need: Callable[[Any, str], str], targets: TargetsOf):
    out = []
    for i, r in enumerate(raw):
        label = str(r.get("label") or "").strip()
        if not label:
            raise RecipeError(f"Rule {i + 1} has no label", "bad_label")
        what = f"Rule {i + 1}"

        def side(t: Any, older: Any, what: str = what) -> list[str] | None:
            if _has_targets(t):
                return targets(t, what)
            return [need(n, what) for n in older] if older else None

        out.append(
            {
                "id": str(r.get("id") or "").strip() or f"r{i + 1}-{slug(label)}"[:40],
                "label": label,
                "from_nodes": side(r.get("a"), r.get("from_nodes")),
                "to_nodes": side(r.get("b"), r.get("to_nodes")),
                "protocol": r.get("protocol") or "any",
                "port": r.get("port"),
                "either_direction": True,
            }
        )
    return out


def targets_resolver(
    *,
    known: set[str],
    data: dict[str, Any] | None,
    groups: list[dict[str, Any]] | None,
    devs: dict[str, groups_mod.Device] | None = None,
) -> TargetsOf:
    """``targets(t, what)``: the devices a ``DatasetTargets`` names (its nodes,
    its groups' members, its subnets' hosts: a leg in one counts), in
    topology order."""
    data = data or {}
    devs = devs if devs is not None else groups_mod.devices(data)
    by_group = {str(g["id"]): g for g in groups or []}
    subnet_ids = {str(sn.get("id")) for _, sn in iter_subnets(data)}

    def targets(t: dict[str, Any] | None, what: str) -> list[str]:
        t = t or {}
        nodes = [str(n) for n in t.get("nodes") or [] if str(n)]
        for n in nodes:
            if n not in known:
                raise RecipeError(
                    f"{what} names no device {n!r} of this topology", "unknown_node", node=n
                )
        picked = set(nodes)
        for gid in t.get("groups") or []:
            g = by_group.get(str(gid))
            if g is None:
                raise RecipeError(f"{what} names no group {gid!r}", "unknown_group", group=gid)
            picked.update(g["members"])
        subnets = [str(s) for s in t.get("subnets") or []]
        for sid in subnets:
            if sid not in subnet_ids:
                raise RecipeError(
                    f"{what} names no subnet {sid!r} of this topology", "unknown_subnet", subnet=sid
                )
        if subnets:  # their hosts: routers and switches only when named
            picked.update(
                d
                for d in groups_mod.members({"members": {"subnets": subnets}}, devs, data)
                if devs[d].role == "host"
            )
        ordered = [d for d in devs if d in picked]
        return ordered + [n for n in nodes if n not in devs]

    return targets


def labeling_of(
    raw: dict[str, Any],
    *,
    known: set[str],
    labels: list[str] | None = None,
    data: dict[str, Any] | None = None,
    groups: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """The labeling a build uses: label order, default label, rules, margins.
    ``data`` and ``groups`` (the recording's, with members) resolve rules
    that name groups or subnets."""

    def need(node: Any, what: str) -> str:
        node = str(node or "")
        if node not in known:
            raise RecipeError(
                f"{what} names no node {node!r} of this topology", "unknown_node", node=node
            )
        return node

    order = labels if labels is not None else _labels(raw)
    targets = targets_resolver(known=known, data=data, groups=groups)
    rules = _rules(list(raw.get("rules") or []), need, targets)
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
    the block's seed picks its start offset and its order of destinations).
    Repeating: it cycles through its own shuffled destinations (at most
    ``MAX_DESTINATIONS``); once: it runs once per destination, in order."""
    rng = random.Random(f"{block['seed']}:{index}")
    node = block["members"][index]
    dests = [ip for n, ip in block.get("dest_ips") or [] if n != node]
    body = str(block["template"])
    for placeholder in PLACEHOLDERS:
        body = body.replace(placeholder, "${target}")
    every = float(block.get("every_s") or 2.0)
    if block["run_kind"] == "repeat":
        rng.shuffle(dests)
        dests = dests[:MAX_DESTINATIONS]
        offset = f"sleep {rng.uniform(0, every):.2f}; "
        if dests:
            return (
                f'set -- {" ".join(dests)}; {offset}while :; do for target in "$@"; do '
                f"( {body} ); sleep {_seconds(every)}; done; done"
            )
        return f"{offset}while :; do ( {body} ); sleep {_seconds(every)}; done"
    if dests:
        return f"for target in {' '.join(dests)}; do ( {body} ); done"
    return body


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


def activity_of(raw: dict[str, Any]) -> list[dict[str, Any]]:
    """The recipe's timeline: its ``activity``, else the older ``background``
    (everything at the start, till the end) then ``steps`` (one after
    another) as items. Older items keep their block ids (``bg1``, ``step2``)."""
    items = [dict(x) for x in raw.get("activity") or []]
    if items:
        return items
    out: list[dict[str, Any]] = []
    for i, b in enumerate(raw.get("background") or []):
        kind = b.get("kind")
        what = f"Background {i + 1}"
        if b.get("group"):
            on: dict[str, Any] = {"groups": [b["group"]]}
        else:
            on = {"nodes": [b["node"]] if b.get("node") else []}
        base = {
            "id": b.get("id") or "",
            "on": on,
            "to": {"groups": [b["to_group"]]} if b.get("to_group") else {},
            "start": "with" if i else "after",
            "stop": "end",
            "label": b.get("label") or "",
            "_prefix": f"bg{i + 1}",
            "_what": what,
        }
        if kind == "traffic":
            item = {
                **base,
                "kind": "traffic",
                "protocol": b.get("protocol") or "tcp",
                "bitrate": str(b.get("bitrate") or "1M"),
            }
            if not b.get("group"):
                item["_flows"] = list(b.get("flows") or [])
        elif kind in ("repeat", "run"):
            item = {
                **base,
                "kind": "command",
                "command": b.get("command") or "",
                "repeat_s": float(b.get("every_s") or 2.0) if kind == "repeat" else None,
            }
        else:
            raise RecipeError(f"{what} has an unknown kind {kind!r}", "bad_kind")
        out.append(item)
    for i, st in enumerate(raw.get("steps") or []):
        kind = st.get("kind")
        what = f"Step {i + 1}"
        base = {
            "id": st.get("id") or "",
            "start": "after",
            "label": st.get("label") or "",
            "seconds": st.get("seconds"),
            "_prefix": f"step{i + 1}",
            "_what": what,
        }
        if kind == "wait":
            out.append({**base, "kind": "wait", "stop": "after"})
        elif kind == "command":
            out.append(
                {
                    **base,
                    "kind": "command",
                    "on": {"nodes": [st["node"]] if st.get("node") else []},
                    "command": st.get("command") or "",
                    "stop": "after" if st.get("seconds") else "exit",
                    "also": {"nodes": list(st.get("also_from") or [])},
                }
            )
        else:
            raise RecipeError(f"{what} has an unknown kind {kind!r}", "bad_kind")
    return out


EVERYDAY_WORDS = {"web": "Web pages", "dns": "DNS lookups", "modbus": "Modbus polling"}
RUN_OF_STOP = {"exit": "done", "after": "for", "end": "until_end"}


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
    subnet_names = {
        str(sn.get("id")): str(sn.get("name") or sn.get("id")) for _, sn in iter_subnets(data)
    }
    home_ip = {
        str(c.get("id")): str(c.get("ip") or "").strip()
        for _, _, c in _iter_containers(data)
        if str(c.get("ip") or "").strip()
    }
    items = activity_of(raw)
    if len(items) > max_blocks:
        raise RecipeError(
            f"The recipe has {len(items)} activities; the limit is {max_blocks}",
            "too_many_blocks",
            limit=max_blocks,
        )
    targets = targets_resolver(known=known, data=data, groups=groups, devs=devs)

    def name_of(node: str) -> str:
        return names.get(node, node)

    def describe(t: dict[str, Any] | None) -> str:
        t = t or {}
        parts = [by_group[g]["name"] for g in t.get("groups") or [] if g in by_group]
        parts += [subnet_names.get(s, s) for s in t.get("subnets") or []]
        parts += [name_of(n) for n in t.get("nodes") or []]
        if len(parts) <= 2:
            return ", ".join(parts) or "?"
        return f"{parts[0]} +{len(parts) - 1}"

    def deployed_in(nodes: list[str], what: str, empty: str) -> list[str]:
        running = [n for n in nodes if n in deployed]
        if not running:
            raise RecipeError(f"{what}: {empty}", "node_not_deployed")
        return running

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

    for n, item in enumerate(items):
        kind = item.get("kind")
        label = str(item.get("label") or "").strip()
        bid = (str(item.get("_prefix") or f"a{n + 1}") + (f"-{slug(label)}" if label else ""))[:40]
        what = str(item.get("_what") or f"Activity {n + 1}")
        start = "with" if n and item.get("start") == "with" else "after"
        seconds = item.get("seconds")
        run = RUN_OF_STOP.get(str(item.get("stop") or "exit"), "done")
        common = {"id": bid, "item_id": item.get("id"), "label": label}

        if kind == "wait":
            if not (seconds and float(seconds) > 0):
                raise RecipeError(f"{what}: say how long to wait", "bad_timing")
            block(
                **common,
                section="steps",
                kind="wait",
                name=f"Wait {_seconds(float(seconds))} s",
                timing={"start": start, "offset_s": 0.0, "run": "for", "seconds": float(seconds)},
            )
            continue
        if kind not in ("command", "traffic", "everyday"):
            raise RecipeError(f"{what} has an unknown kind {kind!r}", "bad_kind")

        repeat = item.get("repeat_s") if kind == "command" else None
        every = float(repeat) if repeat else None
        if run == "done" and (every or kind != "command"):
            run = "until_end"  # a repeating command, or traffic, never ends by itself
        if run == "for" and not (seconds and float(seconds) > 0):
            raise RecipeError(f"{what}: say how long it runs", "bad_timing")
        timing = {
            "start": start,
            "offset_s": 0.0,
            "run": run,
            "seconds": float(seconds) if run == "for" else None,
        }
        section = "background" if run == "until_end" else "steps"
        on = item.get("on") or {}

        if kind in ("traffic", "everyday"):
            flows = item.get("_flows")
            if flows is not None:  # an older recipe's own flows
                if not flows:
                    raise RecipeError(f"{what} has no flows", "empty_traffic", item=item.get("id"))
                ends = " · ".join(
                    f"{name_of(f.get('client', ''))} → {name_of(f.get('server', ''))}"
                    for f in flows[:3]
                )
                block(
                    **common,
                    section=section,
                    kind="traffic",
                    name=f"Traffic {ends}",
                    timing=timing,
                    flows=list(flows),
                    patterns=[],
                )
                continue
            if not _has_targets(on):
                raise RecipeError(f"{what}: pick the devices it sends from", "empty_traffic")
            if not _has_targets(item.get("to")):
                raise RecipeError(f"{what}: pick the devices it sends to", "empty_traffic")
            clients = deployed_in(targets(on, what), what, "no sending device is deployed")
            servers = deployed_in(
                targets(item.get("to"), what), what, "no receiving device is deployed"
            )
            if kind == "everyday":
                if len(clients) == 1 and clients == servers:
                    raise RecipeError(f"{what}: it sends to itself", "empty_traffic")
                service, pace = item.get("service") or "web", item.get("pace") or "normal"
                block(
                    **common,
                    section=section,
                    kind="traffic",
                    name=f"Everyday traffic {describe(on)} → {describe(item.get('to'))}",
                    who=f"{describe(on)} → {describe(item.get('to'))}",
                    shown=f"{EVERYDAY_WORDS[service]}, {pace} pace",
                    timing=timing,
                    flows=[],
                    patterns=[],
                    everyday=[
                        {
                            "id": "e1",
                            "senders": clients,
                            "receivers": servers,
                            "service": service,
                            "pace": pace,
                            "seed": int(item.get("seed", 1)),
                        }
                    ],
                )
                continue
            block(
                **common,
                section=section,
                kind="traffic",
                name=f"Traffic {describe(on)} → {describe(item.get('to'))}",
                who=f"{describe(on)} → {describe(item.get('to'))}",
                shown=f"{str(item.get('protocol') or 'tcp').upper()} {item.get('bitrate') or '1M'}",
                timing=timing,
                flows=[],
                patterns=[
                    {
                        "id": "p1",
                        "kind": "clients_to_servers",
                        "clients": clients,
                        "servers": servers,
                        "each": "one",
                        "protocol": item.get("protocol") or "tcp",
                        "bitrate": str(item.get("bitrate") or "1M"),
                    }
                ],
            )
            continue

        # A command.
        command = str(item.get("command") or "").strip()
        if not command:
            raise RecipeError(f"{what} has no command", "empty_command", item=item.get("id"))
        if not _has_targets(on):
            raise RecipeError(f"{what}: pick a device", "unknown_node", node="")
        picked = targets(on, what)
        for node in on.get("nodes") or []:
            if node not in deployed:
                raise RecipeError(
                    f"{what} runs on {node!r}, which is not deployed",
                    "node_not_deployed",
                    node=node,
                )
        running = deployed_in(picked, what, "none of its devices is deployed")
        to_nodes = [x for x in targets(item.get("to"), what) if x in deployed]
        dest_ips = [[x, home_ip[x]] for x in to_nodes if x in home_ip]
        uses_to = uses_target(command)
        if uses_to and not dest_ips:
            raise RecipeError(f"{what}: {{target}} needs targets with addresses", "no_destinations")
        also = targets(item.get("also"), what)
        where = describe(on)
        if every:
            prefix = f"Every {_seconds(every)} s on {where}"
        elif run == "until_end":
            prefix = f"On {where}"
        else:
            prefix = where
        single = (
            len(running) == 1 and not uses_to and not on.get("groups") and not on.get("subnets")
        )
        if single:
            node = running[0]
            block(
                **common,
                section=section,
                kind="loop" if every else "command",
                name=f"{prefix}: {_short(command)}",
                who=where,
                shown=command,
                timing=timing,
                node=node,
                command=loop_command(command, every) if every else command,
                every_s=every or 2.0,
                nodes=[node],
                attribution={"via": ssh_targets(command, resolve), "also": also},
            )
            continue
        block(
            **common,
            section=section,
            kind="group",
            run_kind="repeat" if every else "run",
            name=f"{prefix}: {_short(command)}",
            who=where,
            shown=command,
            timing=timing,
            group=next(iter(on.get("groups") or []), ""),
            template=command,
            every_s=every or 2.0,
            members=running,
            dest_ips=dest_ips,
            seed=f"{raw.get('id') or ''}:{item.get('id') or bid}",
            nodes=running,
            attribution={"targets": to_nodes if dest_ips else [], "also": also},
        )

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
        "labeling": labeling_of(raw, known=known, labels=order, data=data, groups=groups),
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
