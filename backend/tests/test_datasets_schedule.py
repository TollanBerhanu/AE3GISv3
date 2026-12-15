"""A recording's timeline: stages, offsets, run modes, when it is over."""

from __future__ import annotations

import pytest

from domain.datasets.recipe import RecipeError, expand, loop_command, ssh_hosts
from domain.datasets.schedule import BlockTiming, Timeline, TimelineError, stages, validate


def B(bid, start="after", run="done", seconds=None, offset=0.0):  # noqa: N802
    return BlockTiming(id=bid, start=start, offset_s=offset, run=run, seconds=seconds)


def test_with_joins_a_stage_after_starts_a_new_one():
    blocks = [B("poll", run="until_end"), B("iperf", "with", "for", 60), B("scan"), B("write")]
    assert [[b.id for b in s] for s in stages(blocks)] == [["poll", "iperf"], ["scan"], ["write"]]


def test_until_end_blocks_never_hold_the_next_stage():
    tl = Timeline([B("poll", run="until_end"), B("wait", run="for", seconds=10), B("scan")], t0=100)
    assert tl.due(100) == ["poll"]
    tl.started("poll", 100)
    # "wait" is a stage of its own, after "poll" (which only has to start).
    assert tl.due(100) == ["wait"]
    tl.started("wait", 100)
    assert tl.deadline("wait") == 110
    assert tl.due(105) == []
    tl.ended("wait", 110)
    assert tl.due(110) == ["scan"]
    tl.started("scan", 110)
    assert not tl.over(111)
    tl.ended("scan", 115, "ok")
    assert tl.why_over(115) == "completed"
    assert tl.running() == ["poll"]  # cut by the recording at the end


def test_a_stage_waits_for_every_finite_member_and_offsets_count_from_its_start():
    tl = Timeline(
        [B("a", run="for", seconds=5), B("b", "with", "for", 20, offset=2), B("c", offset=3)],
        t0=0,
    )
    assert tl.due(0) == ["a"]
    tl.started("a", 0)
    assert tl.due(1) == []
    assert tl.next_wakeup(1) == 2
    assert tl.due(2) == ["b"]
    tl.started("b", 2)
    tl.ended("a", 5)
    assert tl.due(10) == []  # b still runs
    tl.ended("b", 22)
    assert tl.start_at("c") == 25  # released at 22, then 3 s
    assert tl.due(24) == [] and tl.due(25) == ["c"]


def test_a_duration_ends_the_recording_and_later_blocks_never_start():
    tl = Timeline(
        [B("poll", run="until_end"), B("long", run="for", seconds=600)], t0=0, duration_s=30
    )
    tl.started("poll", 0)
    tl.started("long", 0)
    assert tl.why_over(29) is None and tl.why_over(30) == "duration"
    assert tl.due(31) == []


def test_the_hard_cap_wins():
    tl = Timeline([B("x", run="done")], t0=0, max_s=60)
    tl.started("x", 0)
    assert tl.why_over(60) == "limit:time"


def test_validation():
    with pytest.raises(TimelineError) as e:
        validate([B("poll", run="until_end")], None)
    assert e.value.code == "no_end"
    validate([B("poll", run="until_end")], 60)
    with pytest.raises(TimelineError) as e:
        validate([B("w", run="for", seconds=0)], None)
    assert e.value.code == "bad_timing"
    with pytest.raises(TimelineError):
        validate([], None)
    validate([], 30)  # a baseline: capture only


# ── expanding a recipe ─────────────────────────────────────────────────

KNOWN = {"attacker", "historian", "plc", "hmi", "sw"}
DEPLOYED = KNOWN - {"sw"}
NAMES = {"attacker": "attacker", "historian": "historian", "plc": "PLC", "hmi": "HMI", "sw": "sw"}
HOSTS = {"10.0.5.20": "historian", "10.0.3.50": "plc"}


DATA = {
    "sites": [
        {
            "id": "s1",
            "name": "Plant",
            "subnets": [
                {
                    "id": "it",
                    "name": "IT",
                    "cidr": "10.0.5.0/24",
                    "containers": [
                        {
                            "id": "attacker",
                            "name": "attacker",
                            "type": "attacker",
                            "ip": "10.0.5.10",
                        },
                        {
                            "id": "historian",
                            "name": "historian",
                            "type": "database-server",
                            "ip": "10.0.5.20",
                            "interfaces": [{"subnetId": "ot", "ip": "10.0.3.20"}],
                        },
                    ],
                },
                {
                    "id": "ot",
                    "name": "OT",
                    "cidr": "10.0.3.0/24",
                    "containers": [
                        {"id": "plc", "name": "PLC", "type": "plc", "ip": "10.0.3.50"},
                        {"id": "hmi", "name": "HMI", "type": "hmi", "ip": "10.0.3.30"},
                        {"id": "sw", "name": "sw", "type": "switch"},
                    ],
                },
            ],
        }
    ]
}
EVERYTHING = [{"id": "all", "name": "All", "members": {"sites": ["s1"]}}]


def _expand(recipe, max_blocks=64):
    if not recipe.get("groups") and not recipe.get("capture"):
        recipe = {**recipe, "groups": EVERYTHING}
    return expand(
        {"name": "Scenario B", **recipe},
        known=KNOWN,
        deployed=DEPLOYED,
        max_blocks=max_blocks,
        names=NAMES,
        resolve=HOSTS.get,
        data=DATA,
    )


SCENARIO_B = {
    "capture": [{"id": "c1", "target": {"kind": "node", "node_id": "sw"}, "headers_only": True}],
    "background": [
        {
            "id": "a",
            "kind": "repeat",
            "node": "hmi",
            "command": "c104-poll 10.0.3.50",
            "every_s": 2,
            "label": "scada-poll",
        },
        {
            "id": "b",
            "kind": "traffic",
            "label": "bulk",
            "flows": [{"id": "f1", "client": "hmi", "server": "historian"}],
        },
    ],
    "steps": [
        {"id": "s1", "kind": "wait", "seconds": 20},
        {
            "id": "s2",
            "kind": "command",
            "node": "attacker",
            "command": "nmap -sn 10.0.5.0/24",
            "label": "recon",
        },
        {
            "id": "s3",
            "kind": "command",
            "node": "attacker",
            "label": "iec104-control",
            "command": "sshpass -p pass ssh -o StrictHostKeyChecking=no root@10.0.5.20 'c104 open'",
            "seconds": 30,
            "also_from": ["plc"],
        },
    ],
    "labels": [{"name": "iec104-control"}, {"name": "recon"}],
    "default_label": "normal",
    "rules": [
        {
            "from_nodes": ["hmi"],
            "to_nodes": ["plc"],
            "protocol": "tcp",
            "port": 2404,
            "label": "scada-poll",
        }
    ],
}


def test_background_runs_from_the_start_and_steps_follow_in_order():
    out = _expand(SCENARIO_B)
    blocks = out["blocks"]
    assert [b["id"] for b in blocks] == [
        "bg1-scada-poll",
        "bg2-bulk",
        "step1",
        "step2-recon",
        "step3-iec104-control",
    ]
    assert [(b["timing"]["start"], b["timing"]["run"], b["timing"]["seconds"]) for b in blocks] == [
        ("after", "until_end", None),
        ("with", "until_end", None),
        ("after", "for", 20.0),
        ("after", "done", None),
        ("after", "for", 30.0),
    ]
    # The schedule plays them so: background together, then one step after another.
    from domain.datasets.recipe import timing_of

    assert [[b.id for b in st] for st in stages([timing_of(b) for b in blocks])] == [
        ["bg1-scada-poll", "bg2-bulk"],
        ["step1"],
        ["step2-recon"],
        ["step3-iec104-control"],
    ]
    poll, bulk, wait, scan, ctrl = blocks
    assert poll["kind"] == "loop" and poll["command"] == loop_command("c104-poll 10.0.3.50", 2)
    assert poll["name"] == "Every 2 s on HMI: c104-poll 10.0.3.50"
    assert bulk["kind"] == "traffic" and bulk["name"] == "Traffic HMI → historian"
    assert wait["name"] == "Wait 20 s" and wait["label"] == ""
    assert scan["name"] == "attacker: nmap -sn 10.0.5.0/24" and scan["nodes"] == ["attacker"]
    # The historian is reached over ssh: its traffic is the step's too.
    assert ctrl["attribution"]["via"] == ["historian"] and ctrl["attribution"]["also"] == ["plc"]
    # The old capture points read as one group.
    [group] = out["groups"]
    assert (group["id"], group["name"], group["folder"]) == (
        "capture",
        "Capture points",
        "capture-points",
    )
    assert group["members"] == ["sw"] and group["listen"] == "devices"
    assert group["snaplen"] == 128 and group["filter"] == {"mode": "all", "raw": ""}
    lab = out["labeling"]
    # Listed labels first (their order is priority), then the ones only items use.
    assert lab["labels"] == ["iec104-control", "recon", "scada-poll", "bulk"]
    assert lab["default_label"] == "normal" and lab["enabled"] is True
    assert lab["rules"][0] == {
        "id": "r1-scada-poll",
        "label": "scada-poll",
        "from_nodes": ["hmi"],
        "to_nodes": ["plc"],
        "protocol": "tcp",
        "port": 2404,
        "either_direction": True,
    }
    assert out["outputs"]["formats"] == ["csv", "parquet"] and out["source"]["name"] == "Scenario B"


@pytest.mark.parametrize(
    ("command", "hosts"),
    [
        ("ssh root@10.0.5.20 'id'", ["10.0.5.20"]),
        ("ssh -p 2222 -i key admin@historian uptime", ["historian"]),
        ("sshpass -p x ssh -o Foo=bar 10.0.5.20", ["10.0.5.20"]),
        ("timeout 5 /usr/bin/ssh -l root 10.0.5.20 ls; ssh plc", ["10.0.5.20", "plc"]),
        ("nmap -sn 10.0.5.0/24", []),
        ("echo 'ssh", []),
    ],
)
def test_ssh_hosts(command, hosts):
    assert ssh_hosts(command) == hosts


@pytest.mark.parametrize(
    ("recipe", "code"),
    [
        (
            {"steps": [{"id": "x", "kind": "command", "node": "ghost", "command": "id"}]},
            "unknown_node",
        ),
        (
            {"steps": [{"id": "x", "kind": "command", "node": "sw", "command": "id"}]},
            "node_not_deployed",
        ),
        (
            {"steps": [{"id": "x", "kind": "command", "node": "plc", "command": " "}]},
            "empty_command",
        ),
        ({"steps": [{"id": "x", "kind": "command", "node": "", "command": "id"}]}, "unknown_node"),
        ({"steps": [{"id": "x", "kind": "wait"}]}, "bad_timing"),
        (
            {"background": [{"id": "x", "kind": "traffic"}], "options": {"duration_s": 9}},
            "empty_traffic",
        ),
        (
            {"background": [{"id": "x", "kind": "repeat", "node": "hmi", "command": "poll"}]},
            "no_end",
        ),
        (
            {
                "steps": [
                    {
                        "id": "x",
                        "kind": "command",
                        "node": "plc",
                        "command": "id",
                        "also_from": ["ghost"],
                    }
                ]
            },
            "unknown_node",
        ),
        (
            {"options": {"duration_s": 5}, "rules": [{"label": "x", "from_nodes": ["ghost"]}]},
            "unknown_node",
        ),
    ],
)
def test_expand_rejects(recipe, code):
    with pytest.raises(RecipeError) as e:
        _expand(recipe)
    assert e.value.code == code


def test_a_capture_only_recording_needs_a_duration_and_activity_is_capped():
    out = _expand({"options": {"duration_s": 60}})
    assert out["blocks"] == [] and out["duration_s"] == 60
    many = {"steps": [{"id": f"s{i}", "kind": "wait", "seconds": 1} for i in range(3)]}
    with pytest.raises(RecipeError) as e:
        _expand(many, max_blocks=2)
    assert e.value.code == "too_many_blocks"
    assert _expand({**many, "labeled": False})["labeling"]["enabled"] is False
