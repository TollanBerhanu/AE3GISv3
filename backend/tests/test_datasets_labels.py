"""Ledger, addresses and labels: which activity caused which flow."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from domain.datasets.addressing import Address, AddressBook, address_map
from domain.datasets.labels import (
    FlowView,
    Labeler,
    rules_from,
    specs_from_blocks,
    window_label,
)
from domain.datasets.ledger import conns_from_iperf, fold

FIXTURES = Path(__file__).parent / "fixtures" / "iperf3"

# Scenario B's addresses (docs/ics-scenarios): the historian is dual-homed.
BOOK = AddressBook(
    [
        Address("10.0.5.10", "attacker", "attacker"),
        Address("10.0.5.20", "historian", "historian"),
        Address("10.0.3.20", "historian", "historian"),
        Address("10.0.3.50", "plc", "plc"),
        Address("10.0.3.30", "hmi", "hmi"),
        Address("10.0.1.5", "hA", "Host A"),
        Address("10.0.2.5", "hB", "Host B"),
    ]
)


def _first(path: Path) -> dict:
    return json.loads(path.read_text().splitlines()[0])["data"]


# ── ledger ─────────────────────────────────────────────────────────────


def test_fold_closes_what_was_still_open():
    led = fold(
        [
            {"e": "block", "block": "b1", "state": "start", "t": 10.0},
            {
                "e": "proc",
                "block": "b1",
                "proc": "p0",
                "node": "hA",
                "command": "x",
                "state": "start",
                "t": 10.1,
            },
            {"e": "proc", "block": "b1", "proc": "p0", "state": "end", "t": 12.0, "exit": 2},
            {"e": "block", "block": "b1", "state": "end", "t": 12.0, "status": "failed"},
            {"e": "block", "block": "b2", "state": "start", "t": 12.0},
            {"e": "proc", "block": "b2", "proc": "p0", "node": "hB", "state": "start", "t": 12.0},
            {"e": "skipped", "block": "b3", "reason": "stopped"},
        ],
        ended_at=20.0,
    )
    b1, b2, b3 = led.blocks["b1"], led.blocks["b2"], led.blocks["b3"]
    assert (b1.start, b1.end, b1.status) == (10.0, 12.0, "failed")
    assert (b1.procs[0].exit, b1.procs[0].status, b1.procs[0].command) == (2, "failed", "x")
    assert (b2.end, b2.status, b2.procs[0].end, b2.procs[0].status) == (
        20.0,
        "unknown",
        20.0,
        "unknown",
    )
    assert b3.skipped == "stopped" and b3.start is None


def test_iperf_connections_from_real_start_payloads():
    flow = {
        "id": "f1",
        "client": "hA",
        "server": "hB",
        "server_address": "10.0.2.5",
        "port": 5201,
        "protocol": "tcp",
    }
    conns = conns_from_iperf(
        block="t1",
        flow=flow,
        client_start=_first(FIXTURES / "tcp_p2_client.ndjson"),
        server_start=_first(FIXTURES / "tcp_p2_server.ndjson"),
    )
    assert [(c.role, c.client_port, c.server_port) for c in conns] == [
        ("data", 57828, 5201),
        ("data", 57834, 5201),
        ("control", 57822, 5201),
    ]
    assert {c.client_ip for c in conns} == {"10.0.1.5"}
    assert conns_from_iperf(block="t1", flow=flow, client_start=None, server_start=None) == []


# ── addresses ──────────────────────────────────────────────────────────


def test_address_map_merges_plan_and_topology_and_flags_conflicts():
    links = [
        {
            "endpoints": [
                {"node": "r1", "machine_name": "r1", "interface": "eth0", "ip": "10.0.1.1"},
                {"node": "h1", "machine_name": "h1", "interface": "eth0", "ip": "10.0.1.5/24"},
            ]
        }
    ]
    data = {
        "sites": [
            {
                "subnets": [
                    {
                        "id": "s",
                        "containers": [
                            {"id": "sw", "name": "Switch", "type": "switch", "ip": "10.0.1.2"},
                            {
                                "id": "h1",
                                "name": "Host 1",
                                "ip": "10.0.1.5",
                                "interfaces": [{"subnetId": "t", "ip": "10.0.9.5"}],
                            },
                            {"id": "h2", "name": "Dup", "ip": "10.0.1.5"},
                            {"id": "gone", "name": "Not deployed", "ip": "10.0.1.99"},
                        ],
                    }
                ]
            }
        ]
    }
    addrs = address_map(links, data, {"r1": "r1", "h1": "h1", "sw": "sw", "h2": "h2"})
    book = AddressBook(addrs)
    assert book.node_of("10.0.1.1") == "r1"
    assert book.node_of("10.0.1.2") == "sw"  # the switch's management address
    assert book.node_of("10.0.9.5") == "h1"  # a leg
    assert book.node_of("10.0.1.5") is None and book.conflicts["10.0.1.5"] == {"h1", "h2"}
    assert book.node_of("10.0.1.99") is None
    assert book.ips_of("h1") == {"10.0.1.5", "10.0.9.5"}
    assert book.name_of("h1") == "Host 1"
    assert AddressBook([a.to_dict() for a in addrs]).node_of("10.0.1.1") == "r1"


# ── labels ─────────────────────────────────────────────────────────────


def _flow(src, sport, dst, dport, first, proto=6, last=None):
    return FlowView(src, dst, sport, dport, proto, first, last if last is not None else first + 1)


BLOCKS = [
    # Benign background: iperf3 from the HMI to the historian (exact tier).
    {
        "id": "bg",
        "kind": "traffic",
        "label": "benign",
        "class_name": "bulk",
        "planned_flows": [
            {
                "id": "bg-f1",
                "client": "hmi",
                "server": "historian",
                "server_address": "10.0.3.20",
                "port": 5201,
                "protocol": "tcp",
            }
        ],
        "attribution": {},
    },
    # Attacker scans IT and pivots to the historian over ssh (node tier).
    {"id": "s1", "kind": "steps", "label": "attack", "class_name": "recon", "attribution": {}},
    # From the historian (driven over ssh), IEC-104 to the PLC (declared tier).
    {
        "id": "s4",
        "kind": "command",
        "label": "attack",
        "class_name": "control",
        "attribution": {
            "origins": ["attacker"],
            "flows": [
                {"from_node": "historian", "to_node": "plc", "protocol": "tcp", "port": 2404}
            ],
        },
    },
    # Not labelled by the block: its traffic falls to the rules.
    {"id": "n", "kind": "command", "label": "none", "attribution": {}},
]
RULES = [
    {
        "id": "poll",
        "label": "benign",
        "class_name": "scada-poll",
        "from_nodes": ["hmi"],
        "to_nodes": ["plc"],
        "protocol": "tcp",
        "port": 2404,
    },
    {"id": "infra", "label": "benign", "class_name": "infrastructure", "protocol": "ospf"},
]
EVENTS = [
    {"e": "block", "block": "bg", "state": "start", "t": 100.0},
    {"e": "proc", "block": "bg", "proc": "bg-f1.c", "node": "hmi", "state": "start", "t": 100.0},
    {
        "e": "conn",
        "block": "bg",
        "flow": "bg-f1",
        "protocol": "tcp",
        "role": "data",
        "client_node": "hmi",
        "server_node": "historian",
        "client_ip": "10.0.3.30",
        "client_port": 41001,
        "server_ip": "10.0.3.20",
        "server_port": 5201,
    },
    {"e": "block", "block": "s1", "state": "start", "t": 110.0},
    {"e": "proc", "block": "s1", "proc": "s0", "node": "attacker", "state": "start", "t": 110.0},
    {"e": "proc", "block": "s1", "proc": "s0", "state": "end", "t": 120.0, "exit": 0},
    {"e": "block", "block": "s1", "state": "end", "t": 120.0},
    {"e": "block", "block": "s4", "state": "start", "t": 130.0},
    {"e": "proc", "block": "s4", "proc": "p0", "node": "attacker", "state": "start", "t": 130.0},
    {"e": "proc", "block": "s4", "proc": "p0", "state": "end", "t": 140.0, "exit": 0},
    {"e": "block", "block": "s4", "state": "end", "t": 140.0},
    {"e": "block", "block": "n", "state": "start", "t": 150.0},
    {"e": "proc", "block": "n", "proc": "p0", "node": "hA", "state": "start", "t": 150.0},
    {"e": "block", "block": "n", "state": "end", "t": 151.0},
]


@pytest.fixture
def labeler():
    return Labeler(
        specs=specs_from_blocks(BLOCKS),
        ledger=fold(EVENTS, ended_at=200.0),
        book=BOOK,
        rules=rules_from(RULES),
    )


def test_scenario_b_flows(labeler):
    L = labeler.label  # noqa: N806
    # iperf3 data stream: exact, either side seen first.
    r = L(_flow("10.0.3.30", 41001, "10.0.3.20", 5201, 101))
    assert (r.label, r.class_name, r.tier, r.blocks) == ("benign", "bulk", "exact", ("bg",))
    assert L(_flow("10.0.3.20", 5201, "10.0.3.30", 41001, 101)).tier == "exact"
    # Its control connection (port unknown to the ledger here): declared by the block itself.
    assert L(_flow("10.0.3.30", 41000, "10.0.3.20", 5201, 100.2)).tier == "declared"
    # The attacker's scan of IT, and the ssh pivot: the attacker started them during s1.
    r = L(_flow("10.0.5.10", 50000, "10.0.5.20", 22, 111))
    assert (r.label, r.class_name, r.tier) == ("attack", "recon", "node")
    assert L(_flow("10.0.5.10", 0, "10.0.5.99", 0, 119, proto=1)).label == "attack"
    # historian → PLC IEC-104 during s4: declared.
    r = L(_flow("10.0.3.20", 40404, "10.0.3.50", 2404, 133))
    assert (r.label, r.class_name, r.tier, r.blocks) == ("attack", "control", "declared", ("s4",))
    # The HMI polling the PLC: the rule, any time, either direction.
    r = L(_flow("10.0.3.30", 39000, "10.0.3.50", 2404, 135))
    assert (r.label, r.class_name, r.tier, r.rule) == ("benign", "scada-poll", "rule", "poll")
    assert L(_flow("10.0.3.50", 2404, "10.0.3.30", 39000, 5)).rule == "poll"
    assert L(_flow("10.0.3.1", 0, "224.0.0.5", 0, 50, proto=89)).class_name == "infrastructure"


def test_activity_needs_the_flow_to_start_while_the_block_ran(labeler):
    L = labeler.label  # noqa: N806
    # The historian → PLC before s4 started (and before the guard) is not s4's.
    assert L(_flow("10.0.3.20", 40404, "10.0.3.50", 2404, 120)).label == "unlabeled"
    # Within the guard margins it is.
    assert L(_flow("10.0.3.20", 40404, "10.0.3.50", 2404, 129.6)).label == "attack"
    assert L(_flow("10.0.3.20", 40404, "10.0.3.50", 2404, 141.9)).label == "attack"
    assert L(_flow("10.0.3.20", 40404, "10.0.3.50", 2404, 142.1)).label == "unlabeled"
    # A flow the attacker started before s1 (a long one, still running) is not recon.
    assert L(_flow("10.0.5.10", 50000, "10.0.5.20", 22, 100, last=150)).label == "unlabeled"


def test_unlabelled_blocks_and_unknown_traffic_stay_unlabeled(labeler):
    L = labeler.label  # noqa: N806
    assert L(_flow("10.0.1.5", 1, "10.0.2.5", 80, 150.5)).label == "unlabeled"
    r = L(_flow("192.0.2.1", 1, "198.51.100.1", 80, 112))
    assert (r.label, r.tier) == ("unlabeled", "none")


def test_disagreeing_blocks_make_ambiguous_and_classes_mix():
    blocks = [
        {"id": "a", "kind": "command", "label": "attack", "class_name": "exfil", "attribution": {}},
        {
            "id": "b",
            "kind": "command",
            "label": "benign",
            "class_name": "backup",
            "attribution": {},
        },
        {"id": "c", "kind": "command", "label": "attack", "class_name": "recon", "attribution": {}},
    ]
    events = []
    for bid in ("a", "b", "c"):
        events += [
            {"e": "block", "block": bid, "state": "start", "t": 10.0},
            {
                "e": "proc",
                "block": bid,
                "proc": "p",
                "node": "historian",
                "state": "start",
                "t": 10.0,
            },
            {"e": "block", "block": bid, "state": "end", "t": 20.0},
        ]
    flow = _flow("10.0.5.20", 1, "10.0.5.10", 80, 12)
    both = Labeler(specs_from_blocks(blocks), fold(events, ended_at=30), BOOK)
    r = both.label(flow)
    assert (r.label, r.tier, r.blocks) == ("ambiguous", "node", ("a", "b", "c"))
    attacks = Labeler(specs_from_blocks([blocks[0], blocks[2]]), fold(events, ended_at=30), BOOK)
    r = attacks.label(flow)
    assert (r.label, r.class_name) == ("attack", "mixed")


def test_targets_ports_and_scope_narrow_the_node_tier():
    block = {
        "id": "x",
        "kind": "command",
        "label": "attack",
        "class_name": "scan",
        "attribution": {"targets": ["plc"], "ports": [{"protocol": "tcp", "port": 2404}]},
    }
    any_scope = {
        "id": "y",
        "kind": "command",
        "label": "attack",
        "class_name": "listener",
        "attribution": {"scope": "any", "origins": ["hmi"]},
    }
    events = [
        {"e": "block", "block": "x", "state": "start", "t": 0.0},
        {"e": "proc", "block": "x", "proc": "p", "node": "historian", "state": "start", "t": 0.0},
        {"e": "block", "block": "x", "state": "end", "t": 10.0},
        {"e": "block", "block": "y", "state": "start", "t": 0.0},
        {"e": "block", "block": "y", "state": "end", "t": 10.0},
    ]
    lab = Labeler(specs_from_blocks([block, any_scope]), fold(events, ended_at=10), BOOK)
    assert lab.label(_flow("10.0.3.20", 5, "10.0.3.50", 2404, 1)).label == "attack"
    assert lab.label(_flow("10.0.3.20", 5, "10.0.3.50", 502, 1)).label == "unlabeled"
    assert lab.label(_flow("10.0.3.20", 5, "10.0.5.10", 2404, 1)).label == "unlabeled"
    # scope "any": a flow *to* the hmi counts too.
    r = lab.label(_flow("10.0.5.10", 5, "10.0.3.30", 8080, 1))
    assert (r.label, r.class_name) == ("attack", "listener")


def test_window_label():
    assert window_label({"benign": 10, "attack": 1}) == "attack"
    assert window_label({"benign": 10}) == "benign"
    assert window_label({"benign": 10, "unlabeled": 1}) == "unlabeled"
    assert window_label({}) == "unlabeled"
    assert window_label({"ambiguous": 2, "benign": 3}) == "unlabeled"
