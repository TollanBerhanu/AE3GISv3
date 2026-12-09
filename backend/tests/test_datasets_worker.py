"""The build worker on a crafted capture of scenario B: NFStream flows,
every label tier, window and count features, CSV/Parquet, README."""

from __future__ import annotations

import csv
import json

import pytest

from domain.datasets.addressing import Address
from tests import pcapgen as pg

pytest.importorskip("nfstream")
pq = pytest.importorskip("pyarrow.parquet")

from services.datasets import worker  # noqa: E402

T0 = 1_800_000_000.0  # captures started
ATTACKER, HIST_IT, HIST_OT, PLC, HMI = (
    "10.0.5.10",
    "10.0.5.20",
    "10.0.3.20",
    "10.0.3.50",
    "10.0.3.30",
)


def _ledger(path):
    events = [
        {"e": "recording", "state": "capturing", "t": T0},
        # bulk: iperf3 hmi → historian 5201, from 5 s to 8 s (exact).
        {"e": "block", "block": "bulk", "state": "start", "t": T0 + 5},
        {
            "e": "proc",
            "block": "bulk",
            "proc": "f1.c",
            "node": "hmi",
            "state": "start",
            "t": T0 + 5,
        },
        {
            "e": "conn",
            "block": "bulk",
            "flow": "f1",
            "protocol": "tcp",
            "role": "data",
            "client_node": "hmi",
            "server_node": "historian",
            "client_ip": HMI,
            "client_port": 41001,
            "server_ip": HIST_OT,
            "server_port": 5201,
        },
        {"e": "block", "block": "bulk", "state": "end", "t": T0 + 8},
        # pivot: the attacker scans and sshes to the historian, 10–20 s (node).
        {"e": "block", "block": "pivot", "state": "start", "t": T0 + 10},
        {
            "e": "proc",
            "block": "pivot",
            "proc": "s0",
            "node": "attacker",
            "state": "start",
            "t": T0 + 10,
        },
        {"e": "proc", "block": "pivot", "proc": "s0", "state": "end", "t": T0 + 20, "exit": 0},
        {"e": "block", "block": "pivot", "state": "end", "t": T0 + 20},
        # control: over ssh, historian → plc IEC-104, 22–30 s (declared).
        {"e": "block", "block": "control", "state": "start", "t": T0 + 22},
        {
            "e": "proc",
            "block": "control",
            "proc": "p0",
            "node": "attacker",
            "state": "start",
            "t": T0 + 22,
        },
        {"e": "proc", "block": "control", "proc": "p0", "state": "end", "t": T0 + 30, "exit": 0},
        {"e": "block", "block": "control", "state": "end", "t": T0 + 30},
        {"e": "recording", "state": "end", "t": T0 + 40},
    ]
    path.write_text("".join(json.dumps(e) + "\n" for e in events))


def _capture(path):
    packets = []
    packets += pg.tcp_session(T0 + 1, HMI, 39000, PLC, 2404)  # polling: rule
    packets += pg.tcp_session(T0 + 6, HMI, 41001, HIST_OT, 5201)  # iperf3: exact
    packets += pg.tcp_session(T0 + 11, ATTACKER, 50000, HIST_IT, 22)  # ssh pivot: node
    packets += pg.tcp_session(T0 + 23, HIST_OT, 40404, PLC, 2404)  # IEC-104 attack: declared
    packets += pg.tcp_session(T0 + 33, HMI, 39002, PLC, 2404)  # polling again: rule
    packets += pg.tcp_session(T0 + 35, "192.0.2.1", 1234, "192.0.2.2", 80)  # nobody's
    packets += [(T0 + 36, pg.arp(HMI, PLC))]
    pg.write_pcap(path, packets)


def _spec(tmp_path, *, labeled=True, formats=("csv", "parquet")):
    rec = tmp_path / "rec"
    out = tmp_path / "out"
    rec.mkdir()
    _ledger(rec / "ledger.ndjson")
    _capture(rec / "capture-00-ids-eth0.pcap")
    addresses = [
        Address(ATTACKER, "attacker", "attacker"),
        Address(HIST_IT, "historian", "historian"),
        Address(HIST_OT, "historian", "historian"),
        Address(PLC, "plc", "plc"),
        Address(HMI, "hmi", "hmi"),
    ]
    blocks = [
        {
            "id": "bulk",
            "name": "Bulk",
            "kind": "traffic",
            "label": "bulk",
            "attribution": {},
            "nodes": ["hmi", "historian"],
            "planned_flows": [
                {
                    "id": "f1",
                    "client": "hmi",
                    "server": "historian",
                    "server_address": HIST_OT,
                    "port": 5201,
                    "protocol": "tcp",
                }
            ],
        },
        {
            "id": "pivot",
            "name": "Pivot",
            "kind": "command",
            "label": "recon",
            "attribution": {},
            "nodes": ["attacker"],
        },
        {
            "id": "control",
            "name": "Open breaker",
            "kind": "command",
            "label": "iec104-control",
            "nodes": ["attacker"],
            # "ssh root@10.0.5.20 …": the historian's traffic is the step's too.
            "attribution": {"via": ["historian"]},
        },
    ]
    labeling = {
        "enabled": labeled,
        "labels": ["iec104-control", "recon", "scada-poll", "bulk"],
        "default_label": "unlabeled",
        "guard_pre_s": 0.5,
        "guard_post_s": 2.0,
        "rules": [
            {
                "id": "poll",
                "label": "scada-poll",
                "from_nodes": ["hmi"],
                "to_nodes": ["plc"],
                "protocol": "tcp",
                "port": 2404,
                "either_direction": True,
            }
        ],
    }
    outputs = {
        "flows": True,
        "windows": True,
        "counts": True,
        "window_s": 5.0,
        "formats": list(formats),
        "flow_options": {
            "statistical": True,
            "splt": 0,
            "idle_timeout_s": 120,
            "active_timeout_s": 1800,
        },
    }
    return {
        "recording_dir": str(rec),
        "out_dir": str(out),
        "recipe": {"name": "Scenario B", "notes": "", "blocks": blocks},
        "labeling": labeling,
        "outputs": outputs,
        "captures": [{"id": "ids-eth0", "file": "capture-00-ids-eth0.pcap"}],
        "addresses": [a.to_dict() for a in addresses],
        "t0": T0,
        "t_end": T0 + 40,
        "meters": 1,
        "topology": {"id": "t1", "name": "ICS B", "version": 4},
        "recording": {
            "job_id": "r1",
            "started_at": "x",
            "ended_at": "y",
            "duration_s": 40.0,
            "stopped_by": "completed",
            "points": [],
            "blocks": [],
        },
        "build": {"job_id": "b1"},
        "versions": {"nfstream": "6.6.0"},
        "caveats": [],
    }


def _rows(path):
    with path.open() as fh:
        return list(csv.DictReader(fh))


def test_every_tier_through_nfstream(tmp_path):
    result = worker.build(_spec(tmp_path))
    out = tmp_path / "out"
    flows = _rows(out / "flows.csv")
    by_port = {(r["src_ip"], r["dst_port"]): r for r in flows}
    want = {
        (HMI, "2404"): ("scada-poll", "rule"),
        (HMI, "5201"): ("bulk", "exact"),
        (ATTACKER, "22"): ("recon", "node"),
        (HIST_OT, "2404"): ("iec104-control", "node"),  # the step's ssh target
        ("192.0.2.1", "80"): ("unlabeled", "none"),
    }
    for key, labels in want.items():
        r = by_port[key]
        assert (r["label"], r["label_tier"]) == labels, (key, r["label_tier"])
    assert by_port[(ATTACKER, "22")]["src_node"] == "attacker"
    assert by_port[(ATTACKER, "22")]["dst_name"] == "historian"
    assert float(by_port[(HMI, "5201")]["t_start_s"]) == pytest.approx(6.0, abs=0.01)
    assert by_port[(HIST_OT, "2404")]["label_blocks"] == "control"
    assert by_port[(HIST_OT, "2404")]["labels_matched"] == "iec104-control"
    assert len(flows) == 6  # the two polling sessions are separate flows (different ports)

    windows = _rows(out / "windows.csv")
    assert [int(w["window"]) for w in windows] == list(range(8))  # 40 s / 5 s
    lab = {int(w["window"]): w["label"] for w in windows}
    assert lab[0] == "scada-poll"  # polling only
    assert lab[2] == "recon" and lab[4] == "iec104-control"  # ssh pivot; IEC-104 write
    assert lab[1] == "bulk" and int(windows[4]["pkts_iec104_control"]) == 12
    assert lab[7] == "unlabeled"  # the stranger's flow
    assert int(windows[2]["app_ssh"]) == 12 and int(windows[0]["app_iec104"]) == 12
    counts = _rows(out / "counts.csv")
    att = [c for c in counts if c["node"] == "attacker"]
    assert att and att[0]["label"] == "recon" and int(att[0]["syn_out"]) == 1

    assert pq.read_table(out / "flows.parquet").num_rows == len(flows)
    assert pq.read_table(out / "windows.parquet").column("label").to_pylist() == [
        w["label"] for w in windows
    ]
    labels = json.loads((out / "labels.json").read_text())
    assert labels["labels"] == ["iec104-control", "recon", "scada-poll", "bulk", "unlabeled"]
    assert labels["counts"]["flows"] == {
        "iec104-control": 1,
        "recon": 1,
        "scada-poll": 2,
        "bulk": 1,
        "unlabeled": 1,
    }
    assert labels["tiers"] == {"rule": 2, "exact": 1, "node": 2, "none": 1}
    readme = (out / "README.md").read_text()
    for col in ("bidirectional_mean_piat_ms", "label_tier", "uniq_dst_ports", "syn_out"):
        assert f"| `{col}` |" in readme
    m = json.loads((out / "manifest.json").read_text())
    assert m["schema"] == "ae3gis-dataset/1" and m["label_counts"]["flows"]["recon"] == 1
    assert "- **iec104-control**: traffic of Open breaker" in readme
    assert result["rows"]["flows"] == 6 and result["labeled"] is True


def test_unlabelled_build_and_formats(tmp_path):
    result = worker.build(_spec(tmp_path, labeled=False, formats=("parquet",)))
    out = tmp_path / "out"
    assert not (out / "flows.csv").exists() and not (out / "labels.json").exists()
    cols = pq.read_table(out / "flows.parquet").column_names
    assert "label" not in cols and "capture_point" in cols
    assert "label" not in pq.read_table(out / "windows.parquet").column_names
    assert {f["name"] for f in result["files"]} == {
        "README.md",
        "manifest.json",
        "flows.parquet",
        "windows.parquet",
        "counts.parquet",
    }


def test_the_worker_reports_failures(tmp_path, capsys):
    spec = _spec(tmp_path)
    spec["captures"] = [{"id": "x", "file": "missing.pcap"}]
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(spec))
    assert worker.main(["--spec", str(path)]) == 1
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines() if x.startswith("{")]
    assert lines[-1]["k"] == "error"
