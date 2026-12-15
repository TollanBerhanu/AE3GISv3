"""The agent's dataset tools: draft a recipe into the topology (it opens in the
panel), record it, and report the recording and its dataset."""

from __future__ import annotations

import pytest

from services.accounts import Identity
from services.agent.tools import load_all, tools_for
from tests.agent_helpers import call_tool

pytest.importorskip("nfstream")

RECIPE = {
    "name": "Agent dataset",
    "groups": [
        {"name": "Host A", "members": {"nodes": ["hA"]}},
        {
            "name": "Hosts",
            "members": {"types": ["workstation"]},
            "listen": "edge",
            "filter": {"mode": "only", "protocols": ["icmp"]},
        },
    ],
    "activity": [
        {
            "kind": "command",
            "on": {"nodes": ["hB"]},
            "command": "poll",
            "repeat_s": 2,
            "stop": "end",
            "label": "polling",
        },
        {"kind": "wait", "seconds": 0.2},
        {"kind": "command", "on": {"nodes": ["hA"]}, "command": "scan", "label": "recon"},
    ],
    "default_label": "normal",
    "rules": [{"label": "ping", "protocol": "icmp"}],
    "options": {"warmup_s": 0.3, "tail_s": 0},
}


def test_draft_record_and_report(client, app, topology, wait_jobs, fake_engine):
    tid = topology["id"]
    r = call_tool(client, app, "draft_dataset", topology_id=tid, recipe=RECIPE)
    assert not r.is_error, r.text
    rid = r.data["recipe_id"]
    assert rid.startswith("dataset-") and "it is open in the Datasets panel" in r.text
    assert "3. [recon] on Host A $ scan · after the previous, until it exits" in r.text
    assert "1. [polling] on Host B $ poll (again 2 s after each run) · at the start" in r.text
    assert "types workstation · group edge · only icmp" in r.text
    assert "not deployed" in r.text
    assert r.ui == [
        {"type": "topology_changed", "topology_id": tid, "version": 2},
        {"type": "open_view", "topology_id": tid, "view": "datasets", "recipe_id": rid},
    ]
    stored = client.get(f"/api/v1/topologies/{tid}").json()["data"]["datasets"]
    [saved] = stored
    # Ids filled in; every label used is in the list, in order.
    assert all(x["id"] for x in saved["groups"] + saved["activity"])
    assert [x["name"] for x in saved["labels"]] == ["polling", "recon", "ping"]

    # Replacing by id keeps one recipe; a bad node is refused, nothing saved.
    again = call_tool(
        client,
        app,
        "draft_dataset",
        topology_id=tid,
        recipe={**RECIPE, "id": rid, "name": "Renamed"},
    )
    assert not again.is_error and "Updated" in again.text
    bad = call_tool(
        client,
        app,
        "draft_dataset",
        topology_id=tid,
        recipe={
            **RECIPE,
            "activity": [{"kind": "command", "on": {"nodes": ["ghost"]}, "command": "x"}],
        },
    )
    assert bad.is_error and "unknown_node" in bad.text
    data = client.get(f"/api/v1/topologies/{tid}").json()["data"]
    assert [x["name"] for x in data["datasets"]] == ["Renamed"]

    listed = call_tool(client, app, "list_datasets", topology_id=tid)
    assert "Renamed [" in listed.text and "[polling] on Host B $ poll" in listed.text

    client.post(f"/api/v1/topologies/{tid}/deploy")
    wait_jobs()
    fake_engine.exec_results["scan"] = (0, "")
    app.state.settings.dataset_warn_free_bytes = 10**18  # little free disk: a warning
    rec = call_tool(client, app, "record_dataset", topology_id=tid, recipe="Renamed")
    assert not rec.is_error, rec.text
    job_id = rec.data["job_id"]
    assert "3 activity item(s)" in rec.text
    assert "Warning: Only" in rec.text and "of disk is free on the server" in rec.text
    assert {
        "type": "open_view",
        "topology_id": tid,
        "view": "dataset_recording",
        "job_id": job_id,
    } in rec.ui
    wait_jobs()

    got = call_tool(client, app, "get_dataset", recording_id=job_id)
    assert not got.is_error, got.text
    assert "succeeded" in got.text and "ended: completed" in got.text
    assert "Host A: scan [recon]: ok" in got.text
    assert got.data["download_url"].endswith("/download") and "Host A flows: ping" in got.text
    assert "group Hosts [" in got.text and "filter 'icmp or icmp6'" in got.text
    assert len(got.data["group_downloads"]) == 2 and "tables only:" in got.text

    missing = call_tool(client, app, "record_dataset", topology_id=tid, recipe="nope")
    assert missing.is_error and "unknown_recipe" in missing.text


def test_dataset_tools_are_staff_only_and_on_mcp():
    load_all()
    names = {"list_datasets", "draft_dataset", "record_dataset", "get_dataset"}
    student = Identity(user_id="s", username="s", role="student", instructor_id="t")
    teacher = Identity(user_id="t", username="t", role="instructor")
    assert not names & {t.name for t in tools_for(student, "full")}
    assert names <= {t.name for t in tools_for(teacher, "full", surface="mcp")}
