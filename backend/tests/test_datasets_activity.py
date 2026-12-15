"""The activity timeline: items on devices, groups or subnets, each starting
after or with the previous one and stopping when it exits, after some seconds
or at the end; ``{target}`` for targets (``{to}``, its older name, too); older recipes read as a timeline; rules
naming groups and subnets; a group step that ends when its members finish."""

from __future__ import annotations

import json

import pytest

from domain.datasets.recipe import RecipeError, expand, group_command, labeling_of
from tests.test_datasets_groups import DATA, DEVS

GROUPS = [
    {
        "id": "office",
        "name": "Office",
        "members": {"subnets": ["office"], "only_types": ["workstation"]},
    },
    {"id": "srv", "name": "Servers", "members": {"types": ["web-server", "database-server"]}},
]
KNOWN = set(DEVS)


def _expand(activity=None, **extra):
    recipe = {"id": "rec", "name": "T", "groups": GROUPS, **extra}
    if activity is not None:
        recipe["activity"] = activity
    recipe.setdefault("options", {"duration_s": 60})
    names = {d: DEVS[d].name for d in DEVS}
    return expand(
        recipe, known=KNOWN, deployed=KNOWN - {"h3"}, max_blocks=50, names=names, data=DATA
    )


def _shape(blocks):
    """What a block plays, without the ids that differ by form."""
    keep = ("kind", "timing", "node", "command", "nodes", "members", "run_kind", "label")
    return [{k: b.get(k) for k in keep} for b in blocks]


def test_an_older_recipe_reads_as_the_same_timeline():
    older = _expand(
        background=[
            {"kind": "repeat", "node": "h1", "command": "poll", "every_s": 5, "label": "p"},
            {"kind": "run", "group": "srv", "command": "nc -lk 9000"},
        ],
        steps=[
            {"kind": "wait", "seconds": 10},
            {"kind": "command", "node": "h2", "command": "scan", "seconds": 30, "label": "r"},
            {"kind": "command", "node": "h1", "command": "id", "also_from": ["h2"]},
        ],
    )
    newer = _expand(
        [
            {"kind": "command", "on": {"nodes": ["h1"]}, "command": "poll", "repeat_s": 5,
             "stop": "end", "label": "p"},
            {"kind": "command", "on": {"groups": ["srv"]}, "command": "nc -lk 9000",
             "start": "with", "stop": "end"},
            {"kind": "wait", "seconds": 10},
            {"kind": "command", "on": {"nodes": ["h2"]}, "command": "scan", "stop": "after",
             "seconds": 30, "label": "r"},
            {"kind": "command", "on": {"nodes": ["h1"]}, "command": "id",
             "also": {"nodes": ["h2"]}},
        ]
    )  # fmt: skip
    assert _shape(older["blocks"]) == _shape(newer["blocks"])
    # Older items keep their block ids; new ones are numbered in order.
    assert [b["id"] for b in older["blocks"]] == ["bg1-p", "bg2", "step1", "step2-r", "step3"]
    assert [b["id"] for b in newer["blocks"]] == ["a1-p", "a2", "a3", "a4-r", "a5"]
    assert older["blocks"][4]["attribution"]["also"] == ["h2"]
    assert newer["blocks"][4]["attribution"]["also"] == ["h2"]


def test_start_and_stop_become_block_timing():
    blocks = _expand(
        [
            {"kind": "command", "on": {"nodes": ["h1"]}, "command": "a"},
            {"kind": "command", "on": {"nodes": ["h2"]}, "command": "b", "start": "with",
             "stop": "after", "seconds": 20},
            {"kind": "command", "on": {"nodes": ["h1"]}, "command": "c", "repeat_s": 2},
            {"kind": "traffic", "on": {"nodes": ["h1"]}, "to": {"nodes": ["web"]}},
            {"kind": "command", "on": {"nodes": ["h2"]}, "command": "d", "stop": "end"},
        ]
    )["blocks"]  # fmt: skip
    timing = [(b["timing"]["start"], b["timing"]["run"], b["timing"]["seconds"]) for b in blocks]
    assert timing == [
        ("after", "done", None),
        ("with", "for", 20.0),
        ("after", "until_end", None),  # a repeating command never exits by itself
        ("after", "until_end", None),  # nor does iperf3
        ("after", "until_end", None),
    ]
    assert [b["kind"] for b in blocks] == ["command", "command", "loop", "traffic", "command"]
    assert blocks[2]["command"] == "while :; do ( c ); sleep 2; done"


@pytest.mark.parametrize(
    ("activity", "code"),
    [
        ([{"kind": "command", "on": {"nodes": ["h1"]}, "command": "x", "stop": "after"}],
         "bad_timing"),
        ([{"kind": "wait"}], "bad_timing"),
        ([{"kind": "command", "command": "x"}], "unknown_node"),
        ([{"kind": "command", "on": {"nodes": ["h3"]}, "command": "x"}], "node_not_deployed"),
        ([{"kind": "command", "on": {"subnets": ["mars"]}, "command": "x"}], "unknown_subnet"),
        ([{"kind": "command", "on": {"groups": ["ghost"]}, "command": "x"}], "unknown_group"),
        ([{"kind": "command", "on": {"nodes": ["h1"]}, "command": "curl {target}"}],
         "no_destinations"),
        ([{"kind": "traffic", "on": {"nodes": ["h1"]}}], "empty_traffic"),
        ([{"kind": "command", "on": {"nodes": ["h1"]}, "command": " "}], "empty_command"),
    ],
)  # fmt: skip
def test_items_are_checked(activity, code):
    with pytest.raises(RecipeError) as e:
        _expand(activity)
    assert e.value.code == code


def test_nothing_ending_needs_a_duration():
    with pytest.raises(RecipeError) as e:
        _expand(
            [{"kind": "command", "on": {"nodes": ["h1"]}, "command": "x", "stop": "end"}],
            options={},
        )
    assert e.value.code == "no_end"


def test_targets_are_devices_groups_and_subnet_hosts():
    [on_group, on_subnet, on_many] = _expand(
        [
            {"kind": "command", "on": {"groups": ["office"]}, "command": "a", "stop": "end"},
            # A subnet's hosts (a leg in it counts), not its router or switch.
            {"kind": "command", "on": {"subnets": ["office"]}, "command": "b", "stop": "end"},
            {"kind": "command", "on": {"nodes": ["web", "h1"]}, "command": "c", "stop": "end"},
        ]
    )["blocks"]
    assert on_group["kind"] == "group" and on_group["members"] == ["h1", "h2"]  # h3 not deployed
    assert on_subnet["members"] == ["h1", "h2", "fs", "ids"]
    assert on_many["kind"] == "group" and on_many["members"] == ["h1", "web"]  # topology order
    assert on_group["name"] == "On Office: a" and on_many["name"] == "On WEB, H1: c"


def test_to_runs_once_per_target_or_cycles_when_repeating():
    once, cycling = _expand(
        [
            {"kind": "command", "on": {"nodes": ["h1"]}, "command": "nmap {target}",
             "to": {"nodes": ["web", "db"]}, "label": "recon"},
            {"kind": "command", "on": {"groups": ["office"]}, "command": "curl -s {to}",
             "to": {"subnets": ["servers"]}, "repeat_s": 30, "stop": "end"},
        ]
    )["blocks"]  # fmt: skip
    # One device with {target}: still a group block, run once per target, in order.
    # (The second item spells it {to}, its older name: the same.)
    assert once["kind"] == "group" and once["run_kind"] == "run" and once["members"] == ["h1"]
    assert (
        group_command(once, 0) == "for target in 10.2.0.10 10.2.0.20; do ( nmap ${target} ); done"
    )
    assert once["attribution"]["targets"] == ["web", "db"]
    assert once["timing"]["run"] == "done"
    line = group_command(cycling, 0)
    assert line.startswith("set -- ") and 'while :; do for target in "$@"; do' in line
    assert set(line.split(";")[0].split()[2:]) == {"10.2.0.10", "10.2.0.20", "10.2.0.30"}


def test_traffic_between_targets():
    [traffic] = _expand(
        [
            {"kind": "traffic", "on": {"groups": ["office"]}, "to": {"nodes": ["web", "db"]},
             "protocol": "udp", "bitrate": "5M", "stop": "after", "seconds": 30, "label": "bulk"},
        ]
    )["blocks"]  # fmt: skip
    assert traffic["name"] == "Traffic Office → WEB, DB"
    assert (traffic["who"], traffic["shown"]) == ("Office → WEB, DB", "UDP 5M")
    assert traffic["timing"]["run"] == "for" and traffic["timing"]["seconds"] == 30
    assert traffic["patterns"] == [
        {
            "id": "p1",
            "kind": "clients_to_servers",
            "clients": ["h1", "h2"],
            "servers": ["web", "db"],
            "each": "one",
            "protocol": "udp",
            "bitrate": "5M",
        }
    ]


def test_rules_name_groups_and_subnets():
    out = _expand(
        [{"kind": "wait", "seconds": 1}],
        rules=[
            {"label": "office-web", "a": {"groups": ["office"]}, "b": {"subnets": ["servers"]}},
            {"label": "older", "from_nodes": ["h1"], "to_nodes": None},
        ],
    )
    office_web, older = out["labeling"]["rules"]
    assert office_web["from_nodes"] == ["h1", "h2", "h3"] and office_web["to_nodes"] == [
        "web",
        "db",
        "ids",
    ]
    assert older["from_nodes"] == ["h1"] and older["to_nodes"] is None
    # A rebuild resolves them against the recording's groups.
    again = labeling_of(
        {"rules": [{"label": "x", "a": {"groups": ["office"]}}]},
        known=KNOWN,
        data=DATA,
        groups=out["groups"],
    )
    assert again["rules"][0]["from_nodes"] == ["h1", "h2", "h3"]
    with pytest.raises(RecipeError) as e:
        labeling_of({"rules": [{"label": "x", "a": {"groups": ["office"]}}]}, known=KNOWN)
    assert e.value.code == "unknown_group"


def test_labels_used_by_activity_join_the_list():
    out = _expand(
        [
            {"kind": "command", "on": {"nodes": ["h1"]}, "command": "a", "label": "one"},
            {"kind": "command", "on": {"nodes": ["h2"]}, "command": "b", "label": "two"},
        ],
        labels=[{"name": "two"}],
    )
    assert out["labeling"]["labels"] == ["two", "one"]


# ── on the fake engine ──────────────────────────────────────────────────

V1 = "/api/v1"


def test_a_step_on_a_group_ends_when_every_member_finished(
    client, topology, wait_jobs, fake_engine, monkeypatch
):
    pytest.importorskip("nfstream")
    from services.datasets import blocks as blocks_mod

    monkeypatch.setattr(blocks_mod, "GROUP_POLL_S", 0.2)
    client.post(f"{V1}/topologies/{topology['id']}/deploy")
    wait_jobs()
    # Both members' command keeps running until the test lets it finish.
    fake_engine.detached_running.add("sleep-a-while")
    recipe = {
        "id": "rs",
        "name": "Group step",
        "groups": [{"id": "hosts", "name": "Hosts", "members": {"types": ["workstation"]}}],
        "activity": [
            {"id": "s1", "kind": "command", "on": {"groups": ["hosts"]},
             "command": "sleep-a-while", "label": "work"},
            {"id": "s2", "kind": "command", "on": {"nodes": ["hA"]}, "command": "after"},
        ],
        "options": {"warmup_s": 0, "tail_s": 0, "window_s": 0.5},
    }  # fmt: skip
    rec = client.post(
        f"{V1}/topologies/{topology['id']}/datasets/recordings",
        json={"recipe": recipe, "auto_build": False},
    ).json()

    def started():
        return {n for n, _ in fake_engine.detached}

    import time

    end = time.monotonic() + 5
    while started() != {"hA", "hB"} and time.monotonic() < end:
        time.sleep(0.02)
    assert started() == {"hA", "hB"}
    time.sleep(0.6)  # a few checks: both still marked as running
    assert ("exec", "after") not in fake_engine.calls
    for node in ("hA", "hB"):
        fake_engine.marked_alive[node].clear()  # their commands finish
    wait_jobs()
    out = client.get(f"{V1}/datasets/recordings/{rec['id']}").json()
    assert out["status"] == "succeeded", out["job"]
    first, second = out["result"]["blocks"]
    assert first["status"] == "ok" and second["status"] == "ok"
    ledger = client.get(f"{V1}/jobs/{rec['id']}/artifacts/ledger.ndjson").text.splitlines()
    procs = [json.loads(x) for x in ledger if '"proc"' in x]
    ends = [p for p in procs if p["block"].startswith("a1") and p["state"] == "end"]
    assert sorted(p["node"] for p in ends) == ["hA", "hB"]
    assert all(p["status"] == "ok" for p in ends)


def test_blocks_say_where_they_run_and_what_as_typed():
    # The recording view names blocks as the panel names items ("Office · curl").
    blocks = _expand(
        [
            {"kind": "command", "on": {"groups": ["office"]}, "command": "curl -s http://{target}/",
             "to": {"nodes": ["web"]}, "repeat_s": 2, "stop": "end"},
            {"kind": "command", "on": {"nodes": ["h1"]}, "command": "id"},
        ]
    )["blocks"]  # fmt: skip
    assert [(b["who"], b["shown"]) for b in blocks] == [
        ("Office", "curl -s http://{target}/"),
        ("H1", "id"),
    ]
