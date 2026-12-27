"""Labels for flows and time windows, from the activity ledger (pure).

Labels are names the recipe's author chose (``recon``, ``scada-poll``…), in a
list whose order is their priority: when several match, the higher one wins.
What nothing explains gets the recipe's default label (``unlabeled`` unless
renamed). A flow takes the label of the activity that caused it, found in
tiers; the most specific tier with a match wins:

1. **exact**: a connection a traffic block made (iperf3 names its ports;
   everyday traffic reports each connection and when it was open, and has no
   other tier: another program polling the same PLC must never get its label).
2. **declared**: a flow a block declares, e.g. a traffic block's client →
   server (its control connection, when iperf3's ports are unknown).
3. **node**: a flow one of the block's origin nodes started while the block
   ran: by default the nodes its commands ran on, plus the hosts a step
   reaches over ssh and the nodes it names in ``also_from`` (a traffic block
   has none: its connections say what it sent). Targets and ports narrow it.
4. **rule**: the recipe's rules for traffic no block starts (an HMI polling
   its PLC, routing), first match wins.
5. otherwise the default label (``tier`` none).

Activity tiers need the flow to *start* while the block ran, within the guard
margins (``guard_pre_s`` before its start, ``guard_post_s`` after its end):
traffic a block causes begins during it, and a long flow that was already
running is not the block's. Inside the winning tier the highest-priority label
wins; every label that matched is kept (``matched``).

A window takes the highest-priority label among its packets, else the default.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from domain.datasets.addressing import AddressBook
from domain.datasets.ledger import Conn, Ledger
from domain.traffic.everyday import is_everyday

DEFAULT_LABEL = "unlabeled"
LOW = 1 << 30  # priority of a label missing from the list

PROTOCOLS = {"tcp": 6, "udp": 17, "icmp": 1, "icmp6": 58, "ospf": 89, "igmp": 2}


def proto_number(value: Any) -> int | None:
    """``"tcp"`` → 6, ``17`` → 17, ``"any"``/None → None (any protocol)."""
    if value is None or value == "any" or value == "":
        return None
    if isinstance(value, int):
        return value
    text = str(value).strip().lower()
    if text.isdigit():
        return int(text)
    return PROTOCOLS.get(text)


@dataclass(frozen=True)
class FlowView:
    """What labelling needs of a flow (epoch seconds; NFStream's ``src`` is
    the end that sent the first packet the capture saw)."""

    src_ip: str
    dst_ip: str
    src_port: int
    dst_port: int
    protocol: int
    first: float
    last: float


@dataclass(frozen=True)
class Declared:
    from_node: str
    to_node: str
    protocol: int | None = None
    port: int | None = None


@dataclass(frozen=True)
class LabelSpec:
    """A block's label and how its traffic is recognised."""

    block: str
    label: str
    priority: int = LOW
    origins: tuple[str, ...] | None = None  # None: the nodes its commands ran on
    # Whether, without explicit origins, the nodes its commands ran on are
    # origins. Not for traffic blocks: their connections say exactly what they
    # sent, and an iperf3 client on the HMI must not claim the HMI's polling.
    procs_are_origins: bool = True
    # Nodes whose traffic counts while the block runs: hosts it reaches over
    # ssh, nodes the author named.
    extra: tuple[str, ...] = ()
    scope: str = "initiated"  # initiated | any
    targets: tuple[str, ...] = ()
    ports: tuple[tuple[int | None, int], ...] = ()  # (protocol, port)
    declared: tuple[Declared, ...] = ()


@dataclass(frozen=True)
class Rule:
    id: str
    label: str
    priority: int = LOW
    from_nodes: tuple[str, ...] | None = None  # None: any
    to_nodes: tuple[str, ...] | None = None
    protocol: int | None = None
    port: int | None = None
    either_direction: bool = True


@dataclass(frozen=True)
class LabelResult:
    label: str
    tier: str = "none"  # exact | declared | node | rule | none
    blocks: tuple[str, ...] = ()
    rule: str | None = None
    matched: tuple[str, ...] = ()


# ── building specs and rules from an expanded recipe ────────────────────


def _nodes(value: Any) -> tuple[str, ...] | None:
    if value is None:
        return None
    return tuple(str(v) for v in value)


def priorities(order: Iterable[str]) -> dict[str, int]:
    return {name: i for i, name in enumerate(order)}


def specs_from_blocks(blocks: Iterable[dict[str, Any]], order: list[str]) -> list[LabelSpec]:
    """Label specs of an expanded recipe's labelled blocks. A traffic block
    declares its flows by itself."""
    rank = priorities(order)
    out = []
    for b in blocks:
        label = str(b.get("label") or "").strip()
        if not label:
            continue
        att = b.get("attribution") or {}
        declared = [
            Declared(
                from_node=str(d["from_node"]),
                to_node=str(d["to_node"]),
                protocol=proto_number(d.get("protocol")),
                port=d.get("port"),
            )
            for d in att.get("flows") or []
        ]
        for f in b.get("planned_flows") or []:
            if is_everyday(f):
                continue
            proto = 17 if f.get("protocol") == "udp" else 6
            declared.append(Declared(f["client"], f["server"], proto, f.get("port")))
            if proto == 17:  # iperf3's control connection is TCP
                declared.append(Declared(f["client"], f["server"], 6, f.get("port")))
        out.append(
            LabelSpec(
                block=str(b["id"]),
                label=label,
                priority=rank.get(label, LOW),
                origins=_nodes(att.get("origins")),
                procs_are_origins=b.get("kind") != "traffic",
                extra=tuple(dict.fromkeys([*(att.get("via") or []), *(att.get("also") or [])])),
                scope=str(att.get("scope") or "initiated"),
                targets=tuple(str(t) for t in att.get("targets") or ()),
                ports=tuple(
                    (proto_number(p.get("protocol")), int(p["port"]))
                    for p in att.get("ports") or ()
                ),
                declared=tuple(declared),
            )
        )
    return out


def rules_from(raw: Iterable[dict[str, Any]], order: list[str]) -> list[Rule]:
    rank = priorities(order)
    return [
        Rule(
            id=str(r.get("id") or f"r{i + 1}"),
            label=str(r["label"]),
            priority=rank.get(str(r["label"]), LOW),
            from_nodes=_nodes(r.get("from_nodes")),
            to_nodes=_nodes(r.get("to_nodes")),
            protocol=proto_number(r.get("protocol")),
            port=r.get("port"),
            either_direction=bool(r.get("either_direction", True)),
        )
        for i, r in enumerate(raw)
        if str(r.get("label") or "").strip()
    ]


# ── the labeller ────────────────────────────────────────────────────────


@dataclass
class _Window:
    start: float
    end: float


@dataclass
class _Origin:
    """One node a block's traffic leaves from, while it does."""

    spec: LabelSpec
    node: str
    when: _Window


@dataclass
class Labeler:
    specs: list[LabelSpec]
    ledger: Ledger
    book: AddressBook
    rules: list[Rule] = field(default_factory=list)
    default_label: str = DEFAULT_LABEL
    guard_pre_s: float = 0.5
    guard_post_s: float = 2.0

    def __post_init__(self) -> None:
        self._spec = {s.block: s for s in self.specs}
        # When each block ran, those without a label too.
        self._windows: dict[str, list[_Window]] = {
            b.id: [_Window(b.start, b.end if b.end is not None else b.start)]
            for b in self.ledger.blocks.values()
            if b.start is not None
        }
        self._origins: dict[str, list[_Origin]] = {}

        def origin(spec: LabelSpec, node: str, when: _Window) -> None:
            self._origins.setdefault(node, []).append(_Origin(spec, node, when))

        for s in self.specs:
            rec = self.ledger.blocks.get(s.block)
            if rec is None or rec.start is None:
                continue
            end = rec.end if rec.end is not None else rec.start
            whole = _Window(rec.start, end)
            if s.origins is not None:
                for node in s.origins:
                    origin(s, node, whole)
            elif s.procs_are_origins:
                for p in rec.procs:
                    if p.start is None or not p.node:
                        continue
                    origin(s, p.node, _Window(p.start, p.end if p.end is not None else end))
            for node in s.extra:
                origin(s, node, whole)
        # By protocol, server port and client port (None: not known).
        self._conns: dict[tuple[str, int, int | None], list[Conn]] = {}
        for c in self.ledger.conns:
            key = (c.protocol, c.server_port, c.client_port)
            self._conns.setdefault(key, []).append(c)
        self._unlabeled = LabelResult(self.default_label)

    def _during(self, when: _Window, t: float) -> bool:
        return when.start - self.guard_pre_s <= t <= when.end + self.guard_post_s

    def _block_during(self, block: str, t: float) -> bool:
        return any(self._during(w, t) for w in self._windows.get(block, ()))

    @staticmethod
    def _decide(tier: str, matches: list[LabelSpec]) -> LabelResult:
        ranked = sorted(matches, key=lambda m: (m.priority, m.label))
        labels = tuple(dict.fromkeys(m.label for m in ranked))
        blocks = tuple(sorted({m.block for m in ranked}))
        return LabelResult(ranked[0].label, tier, blocks, None, labels)

    # tiers
    def _exact(self, f: FlowView) -> list[str]:
        """The blocks that made this very connection (labelled or not)."""
        name = "udp" if f.protocol == 17 else "tcp" if f.protocol == 6 else None
        if name is None:
            return []
        out = []
        for port, peer_ip, peer_port in (
            (f.dst_port, f.src_ip, f.src_port),  # as the client opened it
            (f.src_port, f.dst_ip, f.dst_port),  # seen from the server's side first
        ):
            for c in (
                *self._conns.get((name, port, peer_port), ()),
                *self._conns.get((name, port, None), ()),
            ):
                server_ip = f.dst_ip if port == f.dst_port else f.src_ip
                if c.server_ip and c.server_ip != server_ip:
                    continue
                if c.client_ip and c.client_ip not in ("0.0.0.0", peer_ip):
                    continue
                if c.start is not None and not self._during(
                    _Window(c.start, c.end if c.end is not None else float("inf")), f.first
                ):
                    continue
                if self._block_during(c.block, f.first):
                    out.append(c.block)
        return out

    def _declared(self, f: FlowView, src: str | None, dst: str | None) -> list[LabelSpec]:
        out = []
        for s in self.specs:
            for d in s.declared:
                if d.protocol is not None and d.protocol != f.protocol:
                    continue
                forward = src == d.from_node and dst == d.to_node and d.port in (None, f.dst_port)
                backward = src == d.to_node and dst == d.from_node and d.port in (None, f.src_port)
                if (forward or backward) and self._block_during(s.block, f.first):
                    out.append(s)
                    break
        return out

    def _node(self, f: FlowView, src: str | None, dst: str | None) -> list[LabelSpec]:
        out: dict[str, LabelSpec] = {}
        candidates = list(self._origins.get(src or "", ()))
        candidates += [o for o in self._origins.get(dst or "", ()) if o.spec.scope == "any"]
        for o in candidates:
            if o.spec.block in out or not self._during(o.when, f.first):
                continue
            peer, port = (dst, f.dst_port) if o.node == src else (src, f.src_port)
            if o.spec.targets and peer not in o.spec.targets:
                continue
            if o.spec.ports and not any(
                p == port and proto in (None, f.protocol) for proto, p in o.spec.ports
            ):
                continue
            out[o.spec.block] = o.spec
        return list(out.values())

    def _rule(self, f: FlowView, src: str | None, dst: str | None) -> Rule | None:
        def matches(r: Rule, a: str | None, b: str | None, port: int) -> bool:
            if r.from_nodes is not None and a not in r.from_nodes:
                return False
            if r.to_nodes is not None and b not in r.to_nodes:
                return False
            return r.port is None or r.port == port

        for r in self.rules:
            if r.protocol is not None and r.protocol != f.protocol:
                continue
            if matches(r, src, dst, f.dst_port) or (
                r.either_direction and matches(r, dst, src, f.src_port)
            ):
                return r
        return None

    def label(self, f: FlowView) -> LabelResult:
        src, dst = self.book.node_of(f.src_ip), self.book.node_of(f.dst_ip)
        made_by = self._exact(f)
        labelled = [self._spec[b] for b in made_by if b in self._spec]
        if labelled:
            return self._decide("exact", labelled)
        # What a traffic item without a label sent is not some other item's,
        # even one running on the same node: only a rule may name it.
        if not made_by:
            for tier, matches in (
                ("declared", self._declared(f, src, dst)),
                ("node", self._node(f, src, dst)),
            ):
                if matches:
                    return self._decide(tier, matches)
        rule = self._rule(f, src, dst)
        if rule is not None:
            return LabelResult(rule.label, "rule", (), rule.id, (rule.label,))
        return self._unlabeled


def window_label(counts: dict[str, int], order: list[str], default: str) -> str:
    """A window's label: the highest-priority label among its packets, else the default."""
    rank = priorities(order)
    present = [name for name, n in counts.items() if n and name != default]
    if not present:
        return default
    return min(present, key=lambda name: (rank.get(name, LOW), name))
