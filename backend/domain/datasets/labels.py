"""Labels for flows and time windows, from the activity ledger (pure).

Every block of a recipe says what its traffic is: ``attack`` or ``benign``
plus a class (``recon``, ``scada-poll``…), or ``none`` (not labelled by the
block). A flow takes the label of the activity that caused it, found in
tiers; the most specific tier with a match wins:

1. **exact**: a connection a traffic block made (iperf3 names its ports).
2. **declared**: a flow the block declared it causes, e.g. ``historian → plc
   tcp/2404`` for a command the attacker runs on the historian over ssh.
3. **node**: a flow one of the block's origin nodes started (or, with scope
   ``any``, one touching them) while the block ran; by default the origins are
   the nodes its commands ran on (a traffic block has none: its connections
   and declared flows say what it sent). Targets and ports narrow it.
4. **rule**: the recipe's rules for traffic no block starts (an HMI polling
   its PLC, routing protocols), first match wins.
5. otherwise ``unlabeled``: never assumed benign.

Activity tiers need the flow to *start* while the block ran, within the guard
margins (``guard_pre_s`` before its start, ``guard_post_s`` after its end):
traffic a block causes begins during it, and a long flow that was already
running is not the block's. If the matches of the winning tier disagree on
attack/benign the flow is ``ambiguous``; if they agree but name different
classes, its class is ``mixed``.

A window is ``attack`` if any of its packets belong to an attack flow,
``benign`` if it has IP packets and all of them are benign, else
``unlabeled``.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from domain.datasets.addressing import AddressBook
from domain.datasets.ledger import Ledger

ATTACK, BENIGN, UNLABELED, AMBIGUOUS = "attack", "benign", "unlabeled", "ambiguous"
LABELS = (ATTACK, BENIGN, UNLABELED, AMBIGUOUS)
MIXED = "mixed"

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
    label: str  # attack | benign
    class_name: str = ""
    origins: tuple[str, ...] | None = None  # None: the nodes its commands ran on
    # Whether, without explicit origins, the nodes its commands ran on are
    # origins. Not for traffic blocks: their connections say exactly what they
    # sent, and an iperf3 client on the HMI must not claim the HMI's polling.
    procs_are_origins: bool = True
    scope: str = "initiated"  # initiated | any
    targets: tuple[str, ...] = ()
    ports: tuple[tuple[int | None, int], ...] = ()  # (protocol, port)
    declared: tuple[Declared, ...] = ()


@dataclass(frozen=True)
class Rule:
    id: str
    label: str
    class_name: str = ""
    from_nodes: tuple[str, ...] | None = None  # None: any
    to_nodes: tuple[str, ...] | None = None
    protocol: int | None = None
    port: int | None = None
    either_direction: bool = True


@dataclass(frozen=True)
class LabelResult:
    label: str
    class_name: str = ""
    tier: str = "none"  # exact | declared | node | rule | none
    blocks: tuple[str, ...] = ()
    rule: str | None = None


UNLABELED_RESULT = LabelResult(UNLABELED)


# ── building specs and rules from a normalized recipe ───────────────────


def _nodes(value: Any) -> tuple[str, ...] | None:
    if value is None:
        return None
    return tuple(str(v) for v in value)


def specs_from_blocks(blocks: Iterable[dict[str, Any]]) -> list[LabelSpec]:
    """Label specs of a normalized recipe's blocks (those labelled attack or
    benign). A traffic block declares its flows by itself."""
    out = []
    for b in blocks:
        if b.get("label") not in (ATTACK, BENIGN):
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
            proto = 17 if f.get("protocol") == "udp" else 6
            declared.append(Declared(f["client"], f["server"], proto, f.get("port")))
            if proto == 17:  # iperf3's control connection is TCP
                declared.append(Declared(f["client"], f["server"], 6, f.get("port")))
        out.append(
            LabelSpec(
                block=str(b["id"]),
                label=str(b["label"]),
                class_name=str(b.get("class_name") or ""),
                origins=_nodes(att.get("origins")),
                procs_are_origins=b.get("kind") != "traffic",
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


def rules_from(raw: Iterable[dict[str, Any]]) -> list[Rule]:
    return [
        Rule(
            id=str(r.get("id") or f"r{i + 1}"),
            label=str(r["label"]),
            class_name=str(r.get("class_name") or ""),
            from_nodes=_nodes(r.get("from_nodes")),
            to_nodes=_nodes(r.get("to_nodes")),
            protocol=proto_number(r.get("protocol")),
            port=r.get("port"),
            either_direction=bool(r.get("either_direction", True)),
        )
        for i, r in enumerate(raw)
        if r.get("label") in (ATTACK, BENIGN)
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
    guard_pre_s: float = 0.5
    guard_post_s: float = 2.0

    def __post_init__(self) -> None:
        self._spec = {s.block: s for s in self.specs}
        self._windows: dict[str, list[_Window]] = {}
        self._origins: dict[str, list[_Origin]] = {}
        for s in self.specs:
            rec = self.ledger.blocks.get(s.block)
            if rec is None or rec.start is None:
                continue
            end = rec.end if rec.end is not None else rec.start
            self._windows[s.block] = [_Window(rec.start, end)]
            if s.origins is not None:
                for node in s.origins:
                    self._origins.setdefault(node, []).append(
                        _Origin(s, node, _Window(rec.start, end))
                    )
            elif s.procs_are_origins:
                for p in rec.procs:
                    if p.start is None or not p.node:
                        continue
                    pend = p.end if p.end is not None else end
                    self._origins.setdefault(p.node, []).append(
                        _Origin(s, p.node, _Window(p.start, pend))
                    )
        self._conns: dict[tuple[str, int], list[Any]] = {}
        for c in self.ledger.conns:
            if c.block in self._spec:
                self._conns.setdefault((c.protocol, c.server_port), []).append(c)

    def _during(self, when: _Window, t: float) -> bool:
        return when.start - self.guard_pre_s <= t <= when.end + self.guard_post_s

    def _block_during(self, block: str, t: float) -> bool:
        return any(self._during(w, t) for w in self._windows.get(block, ()))

    @staticmethod
    def _decide(tier: str, matches: list[LabelSpec]) -> LabelResult:
        labels = {m.label for m in matches}
        blocks = tuple(sorted({m.block for m in matches}))
        if len(labels) > 1:
            return LabelResult(AMBIGUOUS, "", tier, blocks)
        classes = {m.class_name for m in matches}
        cls = next(iter(classes)) if len(classes) == 1 else MIXED
        return LabelResult(next(iter(labels)), cls, tier, blocks)

    # tiers
    def _exact(self, f: FlowView) -> list[LabelSpec]:
        name = "udp" if f.protocol == 17 else "tcp" if f.protocol == 6 else None
        if name is None:
            return []
        out = []
        for port, peer_ip, peer_port in (
            (f.dst_port, f.src_ip, f.src_port),  # as the client opened it
            (f.src_port, f.dst_ip, f.dst_port),  # seen from the server's side first
        ):
            for c in self._conns.get((name, port), ()):
                server_ip = f.dst_ip if port == f.dst_port else f.src_ip
                if c.server_ip and c.server_ip != server_ip:
                    continue
                if c.client_port is not None and c.client_port != peer_port:
                    continue
                if c.client_ip and c.client_ip not in ("0.0.0.0", peer_ip):
                    continue
                if self._block_during(c.block, f.first):
                    out.append(self._spec[c.block])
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
        ends = [(src, dst, f.dst_port)]
        candidates = list(self._origins.get(src or "", ()))
        for o in self._origins.get(dst or "", ()):
            if o.spec.scope == "any":
                candidates.append(o)
                ends.append((dst, src, f.src_port))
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
        for tier, matches in (
            ("exact", self._exact(f)),
            ("declared", self._declared(f, src, dst)),
            ("node", self._node(f, src, dst)),
        ):
            if matches:
                return self._decide(tier, matches)
        rule = self._rule(f, src, dst)
        if rule is not None:
            return LabelResult(rule.label, rule.class_name, "rule", (), rule.id)
        return UNLABELED_RESULT


def window_label(counts: dict[str, int]) -> str:
    """A window's label from its IP packets per flow label."""
    if counts.get(ATTACK):
        return ATTACK
    ip = sum(counts.values())
    if ip and counts.get(BENIGN, 0) == ip:
        return BENIGN
    return UNLABELED
