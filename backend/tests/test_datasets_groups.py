"""Capture groups: members, where they capture, their filters, group activity."""

from __future__ import annotations

import pytest

from domain.datasets import groups as G
from domain.datasets.addressing import AddressBook, address_map
from domain.datasets.recipe import RecipeError, expand, group_command
from services.datasets import filters


def _c(cid, typ, ip=None, **extra):
    return {"id": cid, "name": cid.upper(), "type": typ, **({"ip": ip} if ip else {}), **extra}


DATA = {
    "sites": [
        {
            "id": "hq",
            "name": "HQ",
            "subnets": [
                {
                    "id": "office",
                    "name": "Office",
                    "cidr": "10.1.0.0/24",
                    "containers": [
                        _c("r1", "router", "10.1.0.1"),
                        _c("sw1", "switch"),
                        _c("h1", "workstation", "10.1.0.10"),
                        _c("h2", "workstation", "10.1.0.11"),
                        _c("h3", "workstation", "10.1.0.12"),
                        _c("fs", "file-server", "10.1.0.20"),
                    ],
                },
                {
                    "id": "servers",
                    "name": "Servers",
                    "cidr": "10.2.0.0/24",
                    "purdueLevel": 3,
                    "containers": [
                        _c("r2", "router", "10.2.0.1"),
                        _c("sw2", "switch"),
                        _c("web", "web-server", "10.2.0.10"),
                        _c("db", "database-server", "10.2.0.20"),
                        _c("ids", "ids", "10.2.0.30", interfaces=[{"subnetId": "office"}]),
                    ],
                },
            ],
        }
    ]
}


def _link(cid, a, ai, b, bi, ips=(None, None)):
    return {
        "collision_domain": f"cd-{cid}",
        "connection_id": cid,
        "from": a,
        "to": b,
        "endpoints": [
            {"node": a, "machine_name": a, "interface": ai, "ip": ips[0]},
            {"node": b, "machine_name": b, "interface": bi, "ip": ips[1]},
        ],
    }


LINKS = [
    _link("c-h1", "h1", "eth0", "sw1", "eth0", ("10.1.0.10", None)),
    _link("c-h2", "h2", "eth0", "sw1", "eth1", ("10.1.0.11", None)),
    _link("c-h3", "h3", "eth0", "sw1", "eth2", ("10.1.0.12", None)),
    _link("c-fs", "fs", "eth0", "sw1", "eth3", ("10.1.0.20", None)),
    _link("c-r1", "sw1", "eth4", "r1", "eth0", (None, "10.1.0.1")),
    _link("c-web", "web", "eth0", "sw2", "eth0", ("10.2.0.10", None)),
    _link("c-db", "db", "eth0", "sw2", "eth1", ("10.2.0.20", None)),
    _link("c-r2", "r2", "eth0", "sw2", "eth2", ("10.2.0.1", None)),
    _link("c-core", "r1", "eth1", "r2", "eth1", ("10.255.0.1", "10.255.0.2")),
]
DEVS = G.devices(DATA)


def members(**spec):
    return G.members({"members": spec}, DEVS, DATA)


def points(listen, member_ids, links=()):
    g = {"listen": listen, "members": {"links": list(links)}}
    return [
        (p.endpoint.node_id, p.endpoint.interface)
        for p in G.points(g, member_ids, LINKS, DEVS, folder="g")
    ]


def test_members_are_a_union_then_narrowed_then_excluded():
    assert members(subnets=["office"]) == [
        "r1",
        "sw1",
        "h1",
        "h2",
        "h3",
        "fs",
        "ids",
    ]  # a leg counts
    assert members(subnets=["office"], only_types=["workstation"]) == ["h1", "h2", "h3"]
    assert members(subnets=["office"], only_types=["workstation"], exclude=["h2"]) == ["h1", "h3"]
    assert members(nodes=["db"], types=["web-server"]) == ["web", "db"]
    assert members(sites=["hq"]) == list(DEVS)
    # Purdue: the servers subnet is level 3: its devices without a level of their own.
    assert members(purdue_levels=[3]) == ["r2", "sw2", "ids"]
    assert members(purdue_levels=[4], only_types=["web-server", "database-server"]) == ["web", "db"]
    assert members() == []


def test_unknown_members_are_refused():
    with pytest.raises(G.GroupError) as e:
        G.check_refs({"name": "G", "members": {"subnets": ["nope"]}}, DEVS, DATA)
    assert e.value.code == "unknown_member"


def test_each_device_captures_every_link_once_at_a_members_end():
    office = members(subnets=["office"])
    # Host ends before the switch's, the router before the switch; the core
    # link at the router (the other end is not a member); the ids' leg is not deployed.
    assert points("devices", office) == [
        ("h1", "eth0"),
        ("h2", "eth0"),
        ("h3", "eth0"),
        ("fs", "eth0"),
        ("r1", "eth0"),
        ("r1", "eth1"),
    ]


def test_the_edge_is_where_the_group_meets_the_rest():
    assert points("edge", members(subnets=["office"])) == [("r1", "eth1")]
    workstations = members(subnets=["office"], only_types=["workstation"])
    assert points("edge", workstations) == [("h1", "eth0"), ("h2", "eth0"), ("h3", "eth0")]
    # A hand-picked link is captured whatever the members (at its "from" end).
    assert points("devices", ["web"], links=["c-core"]) == [("web", "eth0"), ("r1", "eth1")]
    p = G.points({"listen": "devices", "members": {}}, ["h1"], LINKS, DEVS, folder="office")[0]
    assert (p.id, p.dir) == ("h1-eth0", "pcaps/office/h1-eth0")


def _book():
    nodes = {d: d for d in DEVS}
    return AddressBook(address_map(LINKS, DATA, nodes))


def compile_(flt, groups=None):
    return G.compile_filter(flt, book=_book(), group_members=groups or {}, data=DATA)


def test_filters_compile_to_bpf():
    assert compile_({}) == ("", None)
    assert compile_({"mode": "all", "protocols": ["tcp"]}) == ("", None)  # "all" keeps everything
    assert compile_({"mode": "only", "protocols": ["tcp", "dns"]}) == ("tcp or port 53", None)
    assert compile_({"mode": "except", "protocols": ["arp", "ospf"]}) == (
        "not (arp or ip proto 89)",
        None,
    )
    # Peers become addresses, adjacent ones merged; subnets their prefix.
    servers = {"srv": ["web", "db"], "two": ["h1", "h2"]}
    assert compile_({"peers": [{"kind": "group", "id": "srv"}]}, servers)[0] == (
        "host 10.2.0.10 or host 10.2.0.20"
    )
    assert compile_({"peers": [{"kind": "group", "id": "two"}]}, servers)[0] == "net 10.1.0.10/31"
    assert compile_({"peers": [{"kind": "subnet", "id": "servers"}]})[0] == "net 10.2.0.0/24"
    assert compile_({"peers": [{"kind": "node", "id": "r1"}]})[0] == (
        "host 10.1.0.1 or host 10.255.0.1"
    )
    bpf, direction = compile_(
        {
            "mode": "only",
            "protocols": ["http"],
            "peers": [{"kind": "site", "id": "hq"}],
            "ports": ["80", "8000-8100"],
            "direction": "in",
            "raw": "not host 10.9.9.9",
        }
    )
    # Protocols and ports are one list: any of them.
    assert bpf == (
        "(tcp port 80 or tcp port 8080 or port 80 or portrange 8000-8100) "
        "and (net 10.1.0.0/24 or net 10.2.0.0/24) and (not host 10.9.9.9)"
    )
    assert direction == "in"
    assert compile_({"mode": "except", "protocols": ["ssh"], "ports": ["502"]})[0] == (
        "not (tcp port 22 or port 502)"
    )
    assert compile_({"mode": "all", "ports": ["502"]}) == ("", None)  # "all" ignores the list


@pytest.mark.parametrize(
    ("flt", "code"),
    [
        ({"mode": "only", "ports": ["99999"]}, "bad_port"),
        ({"mode": "only", "ports": ["90-80"]}, "bad_port"),
        ({"peers": [{"kind": "node", "id": "sw1"}]}, "empty_peers"),  # no address
    ],
)
def test_bad_filters(flt, code):
    with pytest.raises(G.GroupError) as e:
        compile_(flt)
    assert e.value.code == code


def test_libpcap_checks_capture_filters():
    ok = filters.check_bpf("tcp port 80 and net 10.0.0.0/8")
    if not ok["checked"]:
        pytest.skip("libpcap is not installed here")
    assert ok == {"ok": True, "checked": True, "error": ""}
    bad = filters.check_bpf("tcp port")
    assert bad["ok"] is False and bad["error"]
    assert filters.check_bpf("")["ok"] is True


def test_tcpdump_writes_rolling_chunks_itself():
    argv = G.tcpdump_argv(
        "eth1", "/d/pcaps/g/p", bpf="tcp", direction="in", snaplen=128, chunk_s=600, buffer_kib=512
    )
    assert argv == [
        "tcpdump",
        "-i",
        "eth1",
        "-n",
        "-Z",
        "root",
        "-B",
        "512",
        "-s",
        "128",
        "-Q",
        "in",
        "-G",
        "600",
        "-w",
        "/d/pcaps/g/p/%Y%m%dT%H%M%S.pcap",
        "--",
        "tcp",
    ]
    assert "-Q" not in G.tcpdump_argv(
        "eth0", "/d", bpf="", direction=None, snaplen=0, chunk_s=60, buffer_kib=8
    )


def test_old_capture_points_read_as_groups():
    groups = G.from_capture(
        [
            {"target": {"kind": "node", "node_id": "h1"}},
            {"target": {"kind": "link", "connection_id": "c-core"}},
            {"target": {"kind": "node", "node_id": "db"}, "filter": "tcp", "headers_only": True},
        ]
    )
    assert [(g["id"], g["members"], g["filter"]["raw"], g["headers_only"]) for g in groups] == [
        ("capture", {"nodes": ["h1"], "links": ["c-core"]}, "", False),
        ("capture-2", {"nodes": ["db"], "links": []}, "tcp", True),
    ]


# ── group activity ─────────────────────────────────────────────────────


GROUPS = [
    {
        "id": "office",
        "name": "Office",
        "members": {"subnets": ["office"], "only_types": ["workstation"]},
    },
    {"id": "srv", "name": "Servers", "members": {"types": ["web-server", "database-server"]}},
]


def _expand(background):
    known = set(DEVS)
    return expand(
        {
            "id": "rec",
            "name": "Office",
            "groups": GROUPS,
            "background": background,
            "options": {"duration_s": 60},
        },
        known=known,
        deployed=known - {"h3"},
        max_blocks=8,
        data=DATA,
    )


def test_a_repeat_on_a_group_runs_on_every_deployed_member():
    [block] = _expand(
        [
            {
                "id": "browse",
                "kind": "repeat",
                "group": "office",
                "to_group": "srv",
                "command": "curl -s http://{to}/",
                "every_s": 30,
                "label": "browsing",
            }
        ]
    )["blocks"]
    assert block["kind"] == "group" and block["run_kind"] == "repeat"
    assert block["members"] == ["h1", "h2"] and block["nodes"] == ["h1", "h2"]  # h3 not deployed
    assert block["dest_ips"] == [["web", "10.2.0.10"], ["db", "10.2.0.20"]]
    assert block["attribution"]["targets"] == ["web", "db"]
    assert block["name"] == "Every 30 s on Office: curl -s http://{to}/"
    one = group_command(block, 0)
    assert one == group_command(block, 0)  # seeded: the same every time
    assert one.startswith("set -- ") and 'while :; do for target in "$@"; do' in one
    assert "( curl -s http://${target}/ ); sleep 30; done; done" in one
    assert set(one.split(";")[0].split()[2:]) == {"10.2.0.10", "10.2.0.20"}
    offsets = {group_command(block, i).split("; ")[1] for i in range(2)}
    assert all(o.startswith("sleep ") and 0 <= float(o.split()[1]) < 30 for o in offsets)


def test_run_on_a_group_and_traffic_between_groups():
    run, traffic = _expand(
        [
            {"id": "a", "kind": "run", "group": "srv", "command": "nc -lk 9000"},
            {"id": "b", "kind": "traffic", "group": "office", "to_group": "srv", "bitrate": "2M"},
        ]
    )["blocks"]
    assert group_command(run, 0) == "nc -lk 9000" and run["members"] == ["web", "db"]
    assert traffic["kind"] == "traffic" and traffic["patterns"] == [
        {
            "id": "p1",
            "kind": "clients_to_servers",
            "clients": ["h1", "h2"],
            "servers": ["web", "db"],
            "each": "one",
            "protocol": "tcp",
            "bitrate": "2M",
        }
    ]


@pytest.mark.parametrize(
    ("item", "code"),
    [
        ({"kind": "repeat", "group": "office", "command": "curl {to}"}, "no_destinations"),
        ({"kind": "repeat", "group": "ghost", "command": "id"}, "unknown_group"),
        ({"kind": "traffic", "group": "office"}, "empty_traffic"),
        ({"kind": "repeat", "group": "office", "command": " "}, "empty_command"),
    ],
)
def test_group_activity_is_checked(item, code):
    with pytest.raises(RecipeError) as e:
        _expand([{"id": "x", **item}])
    assert e.value.code == code


def test_groups_are_checked():
    known = set(DEVS)

    def run(groups):
        return expand(
            {"name": "x", "groups": groups, "options": {"duration_s": 5}},
            known=known,
            deployed=known,
            max_blocks=8,
            data=DATA,
        )

    for groups, code in (
        ([], "no_groups"),
        ([{"name": "Empty", "members": {"types": ["plc"]}}], "empty_group"),
        ([{"id": "a", "name": "A", "members": {"nodes": ["h1"]}}] * 2, "duplicate_group"),
        ([{"name": "Bad", "members": {"sites": ["mars"]}}], "unknown_member"),
    ):
        with pytest.raises(RecipeError) as e:
            run(groups)
        assert e.value.code == code
    out = run([{"name": "Office", "members": {"nodes": ["h1"]}}])
    assert (out["groups"][0]["id"], out["groups"][0]["folder"]) == ("g1", "office")
    two = run(
        [
            {"id": "a", "name": "Office", "members": {"nodes": ["h1"]}},
            {"id": "b", "name": "Office", "members": {"nodes": ["h2"]}},
        ]
    )
    assert [g["folder"] for g in two["groups"]] == ["office", "office-2"]
