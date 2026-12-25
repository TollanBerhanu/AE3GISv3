"""Link conditions: reading them, the ``tc`` lines, and running labs following
the saved design (fake engine)."""

from __future__ import annotations

import copy
import json

import pytest

from domain import link_conditions as lc
from domain.agent_views import topology_outline
from domain.export import containerlab, kathara, labspec
from domain.plan import build_lab_plan
from domain.validation import has_errors, validate
from tests.agent_helpers import call_tool
from tests.conftest import TWO_SUBNETS

WAN = {"delayMs": 40, "jitterMs": 2, "rateMbit": 100}
RADIO = {"delayMs": 20, "lossPct": 3}


def _with(conditions: dict) -> dict:
    """The two-subnet demo with conditions on some connections."""
    data = copy.deepcopy(TWO_SUBNETS)
    site = data["sites"][0]
    conns = [*site["subnetConnections"], *(c for s in site["subnets"] for c in s["connections"])]
    for conn in conns:
        if conn["id"] in conditions:
            conn["conditions"] = conditions[conn["id"]]
    return data


# ── the object and the commands ─────────────────────────────────────────


def test_parse_drops_what_is_not_limited():
    assert lc.parse(None) is None and lc.parse({}) is None
    assert lc.parse({"delayMs": 0, "lossPct": None}) is None
    assert lc.parse({"delayMs": 40, "lossPct": 0, "other": 1}) == {"delayMs": 40}


@pytest.mark.parametrize(
    "raw",
    [
        "fast",
        {"delayMs": "40"},
        {"delayMs": True},
        {"delayMs": -1},
        {"lossPct": 101},
        {"delayMs": 5, "jitterMs": 10},
        {"rateMbit": 0.0001},
        {"rateMbit": float("nan")},
    ],
)
def test_parse_refuses_values_a_link_cannot_have(raw):
    with pytest.raises(ValueError):
        lc.parse(raw)
    assert lc.of_connection({"conditions": raw}) is None


def test_the_command_names_every_parameter():
    # Replacing a queue keeps the rate it had unless a new one is named, and a
    # rate also keeps jitter from reordering packets.
    assert " ".join(lc.set_argv("eth1", WAN)) == (
        "tc qdisc replace dev eth1 root netem limit 1184 delay 40ms 2ms loss 0% rate 100000kbit"
    )
    assert " ".join(lc.set_argv("eth0", {"lossPct": 1.5})) == (
        "tc qdisc replace dev eth0 root netem limit 8334 delay 0ms 0ms loss 1.5% rate 10000000kbit"
    )
    slow = lc.set_argv("eth0", {"rateMbit": 0.05})
    assert slow[slow.index("limit") + 1] == "50" and slow[-1] == "50kbit"


def test_plan_links_carry_conditions_only_where_set():
    links = {
        link["connection_id"]: link
        for link in build_lab_plan(_with({"c5": WAN, "c2": {}}), "lab").links()
    }
    assert links["c5"]["conditions"] == WAN
    assert [cid for cid, link in links.items() if "conditions" in link] == ["c5"]


def test_unreadable_conditions_warn_and_never_block():
    diags = validate(_with({"c5": {"delayMs": 5, "jitterMs": 10}}))
    [d] = [d for d in diags if d.code == "connection.conditions_invalid"]
    assert d.severity == "warning" and d.path == "sites[0].subnetConnections[0].conditions"
    assert not has_errors(diags)


def test_exports():
    data = _with({"c5": WAN})
    plan = build_lab_plan(data, "lab")
    spec = labspec.to_labspec(plan, topology_id="t", topology_name="demo")
    assert [link["conditions"] for link in spec["links"] if "conditions" in link] == [WAN]
    node = next(n for n in plan.nodes if n.id == "rA")
    [(iface, _)] = plan.conditions_of(node)
    last = kathara.render_startup(plan, node).splitlines()[-1]
    assert last.startswith(f"command -v tc >/dev/null && tc qdisc replace dev {iface} root netem")
    readme = containerlab.render_readme(build_lab_plan(data, "lab", iface_base=1), name="demo")
    assert readme.count("containerlab tools netem set -n clab-demo-r") == 2
    assert "--delay 40ms --jitter 2ms --rate 100000" in readme
    assert "netem" not in containerlab.render_readme(build_lab_plan(TWO_SUBNETS, "lab"))


# ── running labs ────────────────────────────────────────────────────────


class Lab:
    def __init__(self, client, wait_jobs, data: dict | None = None) -> None:
        self.client, self.wait = client, wait_jobs
        r = client.post("/api/v1/topologies", json={"name": "demo", "data": data or TWO_SUBNETS})
        self.id = r.json()["id"]
        self.url = f"/api/v1/topologies/{self.id}"

    def deploy(self) -> dict:
        job = self.client.post(f"{self.url}/deploy").json()
        self.wait()
        return self.client.get(f"/api/v1/jobs/{job['id']}").json()

    def set(self, **connections) -> dict:
        r = self.client.put(f"{self.url}/link-conditions", json={"connections": connections})
        assert r.status_code == 200, r.text
        self.wait()
        return r.json()

    def runtime(self) -> dict:
        return self.client.get(f"{self.url}/runtime").json()

    def saved(self) -> dict:
        data = self.client.get(self.url).json()["data"]
        return data["sites"][0]["subnetConnections"][0]


@pytest.fixture
def lab(client, wait_jobs):
    return lambda data=None: Lab(client, wait_jobs, data)


def _helpers(fake_engine) -> list:
    return [h for h in fake_engine.started_helpers if h.purpose == "links"]


def test_deploy_conditions_both_ends_through_one_helper(lab, fake_engine):
    topo = lab(_with({"c5": WAN, "c2": RADIO, "c4": RADIO}))
    job = topo.deploy()
    assert [s["name"] for s in job["steps"]][-2:] == ["verify", "links"]
    assert {node for node, _ in fake_engine.qdiscs} == {"rA", "rB", "swA", "hA", "swB", "hB"}
    assert len(fake_engine.qdiscs) == 6  # and nothing on the other links
    assert "delay 40ms 2ms" in fake_engine.qdiscs[("rA", "eth1")]
    [helper] = _helpers(fake_engine)
    assert helper.pid_host and set(helper.cap_add) == {"SYS_ADMIN", "SYS_PTRACE", "NET_ADMIN"}
    assert len(json.loads(helper.files["/ae3gis/spec.json"])["commands"]) == 6
    assert topo.runtime()["link_errors"] == {}


def test_a_lab_without_conditions_has_no_extra_step_or_helper(lab, fake_engine):
    job = lab().deploy()
    assert [s["name"] for s in job["steps"]][-1] == "verify"
    assert _helpers(fake_engine) == []


def test_change_and_clear_on_a_running_lab(lab, fake_engine):
    topo = lab()
    topo.deploy()
    out = topo.set(c5=WAN)
    assert out["version"] == 2 and out["job"]["kind"] == "link_conditions"
    assert topo.saved()["conditions"] == WAN
    assert set(fake_engine.qdiscs) == {("rA", "eth1"), ("rB", "eth1")}

    # Only what changed is touched; the same values again change nothing.
    topo.set(c2=RADIO)
    assert len(json.loads(_helpers(fake_engine)[-1].files["/ae3gis/spec.json"])["commands"]) == 2
    assert topo.set(c5=WAN) == {"version": 3, "job": None}

    topo.set(c5=None, c2=None)
    assert fake_engine.qdiscs == {} and "conditions" not in topo.saved()
    # Deploy and destroy are never blocked by it, and it is no canvas activity.
    assert topo.runtime()["active_job"] is None and topo.runtime()["activity"] == []


def test_saving_the_design_brings_the_running_lab_in_line(lab, client, fake_engine):
    topo = lab()
    topo.deploy()
    client.put(topo.url, json={"data": _with({"c5": WAN})})
    topo.wait()
    assert len(fake_engine.qdiscs) == 2
    # A connection the lab was deployed with but the design lost is left alone.
    gone = copy.deepcopy(TWO_SUBNETS)
    gone["sites"][0]["subnetConnections"] = []
    client.put(topo.url, json={"data": gone})
    topo.wait()
    assert len(fake_engine.qdiscs) == 2


def test_an_idle_topology_only_saves(lab, fake_engine):
    topo = lab()
    assert topo.set(c5=WAN, not_saved=WAN) == {"version": 2, "job": None}
    assert topo.saved()["conditions"] == WAN and _helpers(fake_engine) == []


def test_bad_values_are_refused(lab, client):
    r = client.put(
        f"{lab().url}/link-conditions",
        json={"connections": {"c5": {"delayMs": 1, "jitterMs": 2}}},
    )
    assert r.status_code == 422 and r.json()["code"] == "bad_conditions"


def test_a_kernel_without_netem_still_deploys(lab, client, fake_engine):
    fake_engine.no_netem = True
    topo = lab(_with({"c5": WAN}))
    assert topo.deploy()["status"] == "succeeded"
    rt = topo.runtime()
    assert rt["status"] == "deployed" and "has no NetEm" in rt["link_errors"]["c5"]
    events = client.get(f"{topo.url}/events").json()
    [warning] = [e for e in events if e["type"] == "links.not_conditioned"]
    assert warning["level"] == "warning"
    # Saving something else does not try again; taking the conditions off clears the error.
    assert topo.set(c5=WAN)["job"] is None
    topo.set(c5=None)
    assert topo.runtime()["link_errors"] == {}


def test_other_failures_are_reported_per_link(lab, fake_engine):
    fake_engine.crash_nodes = {"hA": "boom"}
    topo = lab()
    topo.deploy()
    topo.set(c2=RADIO, c5=WAN)
    assert topo.runtime()["link_errors"] == {"c2": "Not running: ha"}
    assert len(fake_engine.qdiscs) == 2
    fake_engine.fail_helper["links"] = "cannot start"
    topo.set(c4=RADIO)
    assert "cannot start" in topo.runtime()["link_errors"]["c4"]


def test_save_and_destroy_then_resume_applies_them_again(lab, client, fake_engine):
    topo = lab(_with({"c5": WAN}))
    topo.deploy()
    client.post(f"{topo.url}/destroy?save=true")
    topo.wait()
    assert fake_engine.qdiscs == {} and topo.runtime()["link_errors"] == {}
    topo.deploy()
    assert len(fake_engine.qdiscs) == 2


def test_open_vswitch_ports_are_claimed_first(lab, fake_engine):
    data = _with({"c2": RADIO})
    switch = data["sites"][0]["subnets"][0]["containers"][1]
    switch["image"] = "ae3gis.local/open-vswitch"
    lab(data).deploy()
    [script] = [c for kind, c in fake_engine.calls if kind == "exec_output"]
    assert "for p in eth1;" in script and "type=linux-noop" in script


def test_a_student_changes_their_copy_only(classroom):
    lesson = classroom.create(classroom.admin)
    alice = classroom.student("alice")
    client = classroom.client
    client.put(
        f"/api/v1/topologies/{lesson['id']}/published",
        json={"published": True},
        headers=classroom.admin,
    )
    mine = client.post(f"/api/v1/topologies/{lesson['id']}/copy", headers=alice).json()
    body = {"connections": {"c5": WAN}}
    url = "/api/v1/topologies/{}/link-conditions"
    assert client.put(url.format(mine["id"]), json=body, headers=alice).status_code == 200
    assert client.put(url.format(lesson["id"]), json=body, headers=alice).status_code == 403


def test_the_agent_edits_and_reads_them(client, app, lab, fake_engine):
    topo = lab()
    topo.deploy()
    r = call_tool(
        client,
        app,
        "edit_topology",
        topology_id=topo.id,
        ops=[{"op": "update", "id": "c5", "set": {"conditions": WAN}}],
    )
    assert "link conditions" in r.text
    topo.wait()
    assert len(fake_engine.qdiscs) == 2
    outline = topology_outline(client.get(topo.url).json()["data"])
    assert "conditions: 40 ms ± 2 ms each way, 100 Mbit/s" in outline
