"""A recording's timeline: stages, offsets, run modes, when it is over."""

from __future__ import annotations

import pytest

from domain.datasets.recipe import RecipeError, loop_command, normalize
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


# ── recipe normalization ───────────────────────────────────────────────

KNOWN = {"attacker", "historian", "plc", "hmi", "sw"}
DEPLOYED = KNOWN - {"sw"}


def _req(blocks, **extra):
    return {"name": "Scenario B", "points": [], "blocks": blocks, **extra}


def test_normalize_builds_final_commands_and_nodes():
    out = normalize(
        _req(
            [
                {
                    "id": "poll",
                    "kind": "loop",
                    "node": "hmi",
                    "command": "poll plc",
                    "every_s": 2,
                    "timing": {"run": "until_end"},
                    "label": "benign",
                    "class_name": "scada-poll",
                },
                {
                    "id": "s3",
                    "kind": "steps",
                    "label": "attack",
                    "class_name": "recon",
                    "steps": [
                        {"node": "historian", "script": "nmap", "args": ["-p", "2404", "a b"]}
                    ],
                    "attribution": {
                        "flows": [
                            {
                                "from_node": "historian",
                                "to_node": "plc",
                                "protocol": "tcp",
                                "port": 2404,
                            }
                        ]
                    },
                },
            ]
        ),
        known=KNOWN,
        deployed=DEPLOYED,
        max_blocks=64,
    )
    poll, s3 = out["blocks"]
    assert (
        poll["command"] == loop_command("poll plc", 2) == "while :; do ( poll plc ); sleep 2; done"
    )
    assert poll["nodes"] == ["hmi"]
    assert s3["steps"] == [{"index": 0, "node": "historian", "command": "nmap -p 2404 'a b'"}]
    assert s3["attribution"]["flows"][0]["port"] == 2404
    assert out["labeling"]["enabled"] is True and out["outputs"]["formats"] == ["csv", "parquet"]


@pytest.mark.parametrize(
    ("block", "code"),
    [
        ({"id": "x", "kind": "command", "node": "ghost", "command": "id"}, "unknown_node"),
        ({"id": "x", "kind": "command", "node": "sw", "command": "id"}, "node_not_deployed"),
        ({"id": "x", "kind": "command", "node": "plc", "command": "  "}, "empty_command"),
        ({"id": "x", "kind": "loop", "node": "plc", "command": "id"}, "bad_run"),
        ({"id": "x", "kind": "wait", "timing": {"run": "for"}}, "bad_timing"),
        ({"id": "x", "kind": "steps", "steps": []}, "empty_steps"),
        ({"id": "x", "kind": "traffic", "timing": {"run": "for", "seconds": 5}}, "empty_traffic"),
        (
            {"id": "x", "kind": "command", "node": "plc", "command": "id", "label": "evil"},
            "bad_label",
        ),
        (
            {
                "id": "x",
                "kind": "command",
                "node": "plc",
                "command": "id",
                "attribution": {"targets": ["ghost"]},
            },
            "unknown_node",
        ),
    ],
)
def test_normalize_rejects(block, code):
    with pytest.raises(RecipeError) as e:
        normalize(_req([block]), known=KNOWN, deployed=DEPLOYED, max_blocks=64)
    assert e.value.code == code


def test_normalize_needs_an_end_and_unique_ids():
    loop = {
        "id": "p",
        "kind": "loop",
        "node": "hmi",
        "command": "x",
        "timing": {"run": "until_end"},
    }
    with pytest.raises(RecipeError) as e:
        normalize(_req([loop]), known=KNOWN, deployed=DEPLOYED, max_blocks=64)
    assert e.value.code == "no_end"
    normalize(_req([loop], duration_s=60), known=KNOWN, deployed=DEPLOYED, max_blocks=64)
    with pytest.raises(RecipeError) as e:
        normalize(_req([loop, loop], duration_s=60), known=KNOWN, deployed=DEPLOYED, max_blocks=64)
    assert e.value.code == "duplicate_block"
    with pytest.raises(RecipeError) as e:
        normalize(_req([loop] * 3, duration_s=60), known=KNOWN, deployed=DEPLOYED, max_blocks=2)
    assert e.value.code == "too_many_blocks"


def test_rules_are_checked_and_unlabelled_blocks_lose_their_class():
    out = normalize(
        _req(
            [
                {
                    "id": "w",
                    "kind": "wait",
                    "timing": {"run": "for", "seconds": 5},
                    "class_name": "ignored",
                }
            ],
            labeling={
                "rules": [
                    {
                        "label": "benign",
                        "class_name": "scada-poll",
                        "from_nodes": ["hmi"],
                        "to_nodes": ["plc"],
                        "protocol": "tcp",
                        "port": 2404,
                    }
                ]
            },
        ),
        known=KNOWN,
        deployed=DEPLOYED,
        max_blocks=64,
    )
    assert out["blocks"][0]["class_name"] == ""
    assert out["labeling"]["rules"][0] == {
        "id": "r1",
        "label": "benign",
        "class_name": "scada-poll",
        "from_nodes": ["hmi"],
        "to_nodes": ["plc"],
        "protocol": "tcp",
        "port": 2404,
        "either_direction": True,
    }
    with pytest.raises(RecipeError):
        normalize(
            _req(
                [], duration_s=5, labeling={"rules": [{"label": "benign", "from_nodes": ["ghost"]}]}
            ),
            known=KNOWN,
            deployed=DEPLOYED,
            max_blocks=64,
        )
