"""Packet headers, window and count features, packet → flow labels, and the
bundle's manifest/README."""

from __future__ import annotations

import struct

import pytest

from domain.datasets.addressing import Address, AddressBook
from domain.datasets.features import (
    APP_NAMES,
    CountFeatures,
    FlowLabels,
    LabelColumns,
    WindowFeatures,
    flow_key,
    label_counts,
)
from domain.datasets.flowcols import flow_columns
from domain.datasets.manifest import manifest, readme
from domain.datasets.packets import parse, read_pcap
from domain.pcap import LINKTYPE_ETHERNET, LINKTYPE_LINUX_SLL, PcapError
from tests import pcapgen as pg

BOOK = AddressBook([Address("10.0.1.5", "hA", "Host A"), Address("10.0.2.5", "hB", "Host B")])


def test_headers_of_tcp_udp_icmp_arp_vlan_and_sll():
    h = parse(pg.tcp("10.0.1.5", 40000, "10.0.2.5", 502, pg.SYN), 1.0, 60, LINKTYPE_ETHERNET)
    assert (h.ip, h.src, h.dst, h.proto, h.sport, h.dport, h.flags, h.ttl) == (
        True,
        "10.0.1.5",
        "10.0.2.5",
        6,
        40000,
        502,
        pg.SYN,
        64,
    )
    h = parse(pg.udp("10.0.1.5", 5353, "10.0.2.5", 53), 1.0, 70, LINKTYPE_ETHERNET)
    assert (h.proto, h.sport, h.dport) == (17, 5353, 53)
    h = parse(pg.icmp("10.0.1.5", "10.0.2.5", typ=3), 1.0, 70, LINKTYPE_ETHERNET)
    assert (h.proto, h.icmp_type, h.sport) == (1, 3, 0)
    h = parse(pg.arp("10.0.1.5", "10.0.1.1"), 1.0, 42, LINKTYPE_ETHERNET)
    assert (h.ip, h.arp, h.src, h.dst) == (False, True, "10.0.1.5", "10.0.1.1")
    frame = pg.tcp("10.0.1.5", 1, "10.0.2.5", 2)
    tagged = frame[:12] + struct.pack("!HH", 0x8100, 7) + frame[12:]
    assert parse(tagged, 1.0, 64, LINKTYPE_ETHERNET).dport == 2
    sll = b"\x00" * 14 + struct.pack("!H", 0x0800) + frame[14:]
    assert parse(sll, 1.0, 60, LINKTYPE_LINUX_SLL).src == "10.0.1.5"
    # Garbage never raises.
    for junk in (b"", b"\x00" * 10, frame[:20]):
        assert parse(junk, 1.0, 10, LINKTYPE_ETHERNET).proto is None
    assert parse(frame, 1.0, 60, 999).src is None


def test_read_pcap(tmp_path):
    path = pg.write_pcap(
        tmp_path / "a.pcap", pg.tcp_session(100.0, "10.0.1.5", 40000, "10.0.2.5", 502)
    )
    hdrs = list(read_pcap(path))
    assert len(hdrs) == 12 and hdrs[0].flags == pg.SYN and hdrs[0].ts == pytest.approx(100.0)
    bad = tmp_path / "bad.pcap"
    bad.write_bytes(b"not a pcap at all, really not one")
    with pytest.raises(PcapError):
        list(read_pcap(bad))


def test_flow_labels_by_key_and_time():
    fl = FlowLabels()
    key = flow_key(6, "10.0.2.5", 502, "10.0.1.5", 40000)
    assert key == flow_key(6, "10.0.1.5", 40000, "10.0.2.5", 502)
    fl.add(key, 100.0, 105.0, "control")
    fl.add(key, 200.0, 201.0, "poll")  # the same 5-tuple, reused later
    assert fl.lookup(key, 100.0) == "control"
    assert fl.lookup(key, 105.001) == "control"
    assert fl.lookup(key, 150.0) is None
    assert fl.lookup(key, 200.5) == "poll"
    assert fl.lookup(flow_key(6, "1.1.1.1", 1, "2.2.2.2", 2), 100) is None


def _feed(fs, packets, labels):
    for ts, frame in packets:
        h = parse(frame, ts, len(frame), LINKTYPE_ETHERNET)
        fs.consume("p1", h, labels(h))


def test_window_features_and_labels():
    t0 = 1000.0
    packets = pg.tcp_session(t0 + 0.1, "10.0.1.5", 40000, "10.0.2.5", 502)  # window 0
    packets += [(t0 + 2.5, pg.arp("10.0.1.5", "10.0.1.1"))]  # window 2: no IP
    packets += [
        (t0 + 3.2 + i * 0.01, pg.udp("10.0.1.5", 6000 + i, "10.0.2.5", 53)) for i in range(5)
    ]
    columns = LabelColumns(["iec104-control", "dns lookups"], "normal")
    wf = WindowFeatures(t0, 1.0, t_end=t0 + 5.0, labels=columns)

    def labels(h):
        if h.proto == 6:
            return "iec104-control"
        if h.proto == 17:
            return "dns lookups"
        return None

    _feed(wf, packets, labels)
    rows = list(wf.rows())
    assert [r["window"] for r in rows] == [0, 1, 2, 3, 4]  # empty windows too, to the end
    w0, w1, w2, w3 = rows[:4]
    assert (w0["packets"], w0["tcp_packets"], w0["tcp_syn"], w0["tcp_synack"]) == (12, 12, 1, 1)
    assert (w0["tcp_fin"], w0["app_modbus"], w0["new_conns"], w0["uniq_pairs"]) == (2, 12, 1, 2)
    assert (w0["label"], w0["labels"], w0["pkts_iec104_control"]) == (
        "iec104-control",
        "iec104-control",
        12,
    )
    assert w0["len_min"] > 0 and w0["iat_mean_ms"] == pytest.approx(10.0, abs=0.5)
    assert (w1["packets"], w1["label"]) == (0, "normal")
    assert (w2["non_ip_packets"], w2["arp_packets"], w2["label"]) == (1, 1, "normal")
    assert (w3["udp_packets"], w3["uniq_dst_ports"], w3["new_conns"], w3["app_dns"]) == (5, 1, 5, 5)
    assert (w3["label"], w3["pkts_dns_lookups"], w3["pkts_normal"]) == ("dns lookups", 5, 0)
    assert w3["t_rel_s"] == 3.0 and w3["t_start"] == 1003.0 and w3["pps"] == 5.0
    names = [c.name for c in wf.columns()]
    assert set(rows[0]) == set(names) and len(names) == len(set(names))
    assert {f"app_{n}" for n in APP_NAMES} <= set(names)

    unlabeled = WindowFeatures(t0, 1.0)
    _feed(unlabeled, packets, labels)
    first = next(unlabeled.rows())
    assert "label" not in first and set(first) == {c.name for c in unlabeled.columns()}


def test_count_features_per_node():
    t0 = 0.0
    scan = [
        (0.1 + i * 0.01, pg.tcp("10.0.1.5", 50000, "10.0.2.5", 20 + i, pg.SYN)) for i in range(10)
    ]
    scan += [
        (0.15 + i * 0.01, pg.tcp("10.0.2.5", 20 + i, "10.0.1.5", 50000, pg.RST | pg.ACK))
        for i in range(10)
    ]
    scan += [
        (0.5, pg.icmp("10.0.2.5", "10.0.1.5", typ=3)),
        (0.6, pg.udp("9.9.9.9", 1, "10.0.2.5", 2)),
    ]
    cf = CountFeatures(t0, 1.0, BOOK, labels=LabelColumns(["recon"], "unlabeled"))
    _feed(cf, scan, lambda h: "recon" if h.src == "10.0.1.5" else None)
    rows = {r["node"]: r for r in cf.rows()}
    a, b = rows["hA"], rows["hB"]
    assert (a["pkts_out"], a["syn_out"], a["dst_ports_out"], a["targets_out"]) == (10, 10, 10, 10)
    assert (a["conns_out"], a["peers_out"], a["rst_in"], a["unreach_in"]) == (10, 1, 10, 1)
    assert (b["syn_in"], b["conns_in"], b["rst_out"], b["peers_in"]) == (10, 11, 10, 2)
    assert (a["label"], a["labels"]) == ("recon", "recon;unlabeled")
    assert b["label"] == "recon" and b["pkts_recon"] == 10 and b["pkts_unlabeled"] == 12
    assert b["labels"] == "recon;unlabeled"
    assert set(a) == {c.name for c in cf.columns()}
    assert a["node_name"] == "Host A"


def test_manifest_and_readme_document_every_column():
    flows = flow_columns(["src_ip", "dst_ip", "bidirectional_packets"], labeled=True)
    wf = WindowFeatures(0.0, 1.0, labels=LabelColumns(["recon", "scada-poll"], "normal"))
    recipe = {
        "name": "Scenario B",
        "notes": "IEC-104 attack with HMI polling",
        "labeling": {
            "enabled": True,
            "labels": ["recon", "scada-poll"],
            "default_label": "normal",
            "guard_pre_s": 0.5,
            "guard_post_s": 2.0,
            "rules": [
                {
                    "id": "r1",
                    "from_nodes": ["hmi"],
                    "to_nodes": None,
                    "protocol": "tcp",
                    "port": 2404,
                    "label": "scada-poll",
                }
            ],
        },
        "blocks": [{"id": "step1-recon", "name": "Scan | sweep", "label": "recon"}],
    }
    m = manifest(
        recipe=recipe,
        recording={
            "started_at": "2026-12-08T10:00:00+00:00",
            "ended_at": "2026-12-08T10:05:00+00:00",
            "duration_s": 300.0,
            "stopped_by": "completed",
            "groups": [
                {
                    "id": "ot",
                    "name": "OT",
                    "members": 4,
                    "listen": "edge",
                    "bpf": "tcp",
                    "direction": "in",
                }
            ],
            "points": [
                {
                    "id": "ot:ids-eth0",
                    "name": "ids-eth0",
                    "group": "ot",
                    "node_name": "ids",
                    "interface": "eth0",
                    "packets": 1234,
                    "dropped_by_kernel": 2,
                }
            ],
            "blocks": [
                {
                    "name": "Scan | sweep",
                    "kind": "command",
                    "nodes": ["attacker"],
                    "id": "step1-recon",
                    "label": "recon",
                    "start_s": 20.0,
                    "end_s": 31.5,
                    "status": "ok",
                }
            ],
        },
        build={"job_id": "b1", "labeled": True},
        topology={"id": "t", "name": "ICS B", "version": 3},
        files=[{"name": "groups/ot/flows.csv", "rows": 1500, "description": "Labelled flows"}],
        groups=[
            {
                "id": "ot",
                "name": "OT",
                "folder": "ot",
                "points": 1,
                "packets": 1234,
                "display_filter": "modbus",
            }
        ],
        counts={
            "flows": label_counts(["recon", "normal", "normal"], ["recon", "scada-poll"], "normal")
        },
        versions={"nfstream": "6.6.0", "ae3gis": "abc123"},
        caveats=["A flow seen at two capture points appears twice."],
    )
    text = readme(m, {"flows.csv": flows, "windows.csv": wf.columns()})
    assert text.startswith("# Scenario B\n")
    assert "| `bidirectional_packets` | int | Packets (both directions) |" in text
    assert "| `label_tier` |" in text and "| `tcp_syn` |" in text
    assert "Scan \\| sweep" in text  # table cells are escaped
    assert "it ended because every block ran" in text and "`pcaps/<group>/<point>/`" in text
    assert "| OT | `ot` | 4 | the group's edge (in only) | tcp | modbus | 1 | 1,234 |" in text
    assert "| `ids-eth0` | OT | ids | eth0 | 1,234 | 2 |" in text
    assert "| `groups/ot/flows.csv` | 1,500 |" in text
    assert "flows (every group): recon 1, normal 2" in text
    assert "| r1 | hmi | any | tcp | 2404 | scada-poll |" in text
    assert "- **recon**: traffic of Scan \\| sweep" in text
    assert "- **scada-poll**: 1 rule" in text and "- **normal**: anything no activity" in text
    assert "| `pkts_scada_poll` | int |" in text
    assert "A flow seen at two capture points appears twice." in text
    assert "nfstream 6.6.0" in text and m["schema"] == "ae3gis-dataset/1"


def test_features_stream_window_by_window():
    # A build flushes the windows that ended before what it has read; every
    # window comes out once, in order, empty ones included; connections idle
    # longer than idle_s are forgotten (a later packet opens a new one).
    def h(ts, sport=40000):
        return parse(pg.tcp("10.0.1.5", sport, "10.0.2.5", 502), ts, 60, LINKTYPE_ETHERNET)

    wf = WindowFeatures(0.0, 1.0, t_end=6.0, idle_s=2.0)
    cf = CountFeatures(0.0, 1.0, BOOK, t_end=6.0)
    for t in (0.1, 0.5, 1.2):
        wf.consume("p", h(t), None)
        cf.consume("p", h(t), None)
    first = list(wf.flush(wf.index(1.2)))
    assert [r["window"] for r in first] == [0] and first[0]["new_conns"] == 1
    assert [(r["window"], r["node"]) for r in cf.flush(1)] == [(0, "hA"), (0, "hB")]
    wf.consume("p", h(4.5), None)  # 3.3 s after the connection's last packet
    cf.consume("p", h(4.5), None)
    assert [r["window"] for r in wf.flush(wf.index(4.5))] == [1, 2, 3]
    rest = list(wf.flush(None))
    assert [r["window"] for r in rest] == [4, 5]
    assert rest[0]["new_conns"] == 1  # forgotten after the idle time, so new again
    assert list(wf.flush(None)) == []
    assert [r["window"] for r in cf.rows()] == [1, 1, 4, 4]
