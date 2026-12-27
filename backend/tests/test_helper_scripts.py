"""The tools image's helper scripts: their pure parsers and one full sweep
over a fake /proc and cgroup tree (the scripts run in Python 3.12 on Alpine)."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parent.parent / "tools" / "nettools"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, TOOLS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


collect = _load("ae3gis_collect")
netns = _load("ae3gis_netns")

PROC_STAT = """cpu  1745 0 453 205565 154 0 232 0 0 0
cpu0 200 0 50 25000 10 0 30 0 0 0
intr 12345
"""
MEMINFO = """MemTotal:        8022576 kB
MemFree:         7016828 kB
MemAvailable:    7285724 kB
Buffers:           10000 kB
Cached:           387352 kB
Slab:              55712 kB
SwapTotal:       1048572 kB
SwapFree:        1048572 kB
"""
PSI = """some avg10=1.23 avg60=0.50 avg300=0.10 total=1077691
full avg10=0.00 avg60=0.00 avg300=0.00 total=0
"""
NET_DEV = """Inter-|   Receive                                                |  Transmit
 face |bytes    packets errs drop fifo frame compressed multicast|bytes    packets errs drop fifo colls carrier compressed
    lo:     500       5    0    0    0     0          0         0      500       5    0    0    0     0       0          0
 tunl0:       0       0    0    0    0     0          0         0        0       0    0    0    0     0       0          0
  eth0:    1106      13    1    2    0     0          0         0      126       3    0    4    0     0       0          0
  eth1:    9000      90    0    0    0     0          0         0     8000      80    0    0    0     0       0          0
"""
TCP6 = """  sl  local_address                         remote_address                        st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode
   0: 00000000000000000000000000000000:1451 00000000000000000000000000000000:0000 0A 00000000:00000000 00:00000000 00000000     0        0 1 1 0000000000000000 100 0 0 10 0
   1: 00000000000000000000000000000000:1452 00000000000000000000000000000000:0000 01 00000000:00000000 00:00000000 00000000     0        0 1 1 0000000000000000 100 0 0 10 0
"""


def test_proc_parsers():
    assert collect.parse_cpu(PROC_STAT) == [1745, 0, 453, 205565, 154, 0, 232, 0]
    mem = collect.parse_meminfo(MEMINFO)
    assert mem["MemTotal"] == 8022576 * 1024 and mem["MemAvailable"] == 7285724 * 1024
    assert "Buffers" not in mem
    assert collect.parse_psi(PSI) == {"some": [1.23, 1077691], "full": [0.0, 0]}
    assert collect.parse_net_dev(NET_DEV) == {
        "eth0": [1106, 13, 1, 2, 126, 3, 0, 4],
        "eth1": [9000, 90, 0, 0, 8000, 80, 0, 0],
    }
    assert collect.parse_flat_keyed("usage_usec 15131\nuser_usec 9\nbad x\n") == {
        "usage_usec": 15131,
        "user_usec": 9,
    }


def test_proc_stat_with_awkward_comm():
    fields = ["S"] + ["0"] * 10 + ["120", "30"] + ["0"] * 8 + ["2500"] + ["0"] * 20
    text = "4242 (my (odd) proc) " + " ".join(fields)
    assert collect.parse_proc_stat(text) == ("my (odd) proc", 150, 2500)


def test_listening_ports_from_tcp6():
    assert netns.listening_ports(TCP6) == {0x1451}  # 5201, LISTEN only


def test_the_driver_says_when_every_client_has_started(monkeypatch):
    # Clients spread over the ramp; once each has started (or failed to),
    # clients_started says so, before the run ends.
    events: list[dict] = []
    monkeypatch.setattr(netns, "emit", events.append)

    async def spawn(pid, argv, **kwargs):
        if argv == ["refused"]:
            raise PermissionError("setns refused")
        return await asyncio.create_subprocess_exec("true", **kwargs)

    procs = [{"id": "f1.s", "pid": 1, "role": "server", "argv": ["srv"]}]
    procs += [
        {"id": f"f{i}.c", "pid": 1, "role": "client", "argv": argv}
        for i, argv in enumerate((["cli"], ["refused"], ["cli"]), start=1)
    ]
    spec = {"mode": "run", "ramp_s": 0.3, "grace_s": 1, "procs": procs}
    assert asyncio.run(netns.run(spec, asyncio.Event(), spawn)) == 0
    kinds = [e["k"] for e in events]
    up = next(e for e in events if e["k"] == "clients_started")
    assert up["n"] == 2 and up["failed"] == ["f2.c"] and up["never_started"] == []
    starts = {e["p"]: e["t"] for e in events if e["k"] == "started"}
    assert set(starts) == {"f1.s", "f1.c", "f3.c"}
    assert starts["f3.c"] - starts["f1.c"] >= 0.15  # two thirds of the ramp apart
    started_at = max(i for i, e in enumerate(events) if e["k"] == "started")
    assert kinds.index("servers_ready") < started_at < kinds.index("clients_started")
    assert kinds.index("clients_started") < kinds.index("done")


def test_commands_report_each_exit_and_output(monkeypatch):
    events: list[dict] = []
    monkeypatch.setattr(netns, "emit", events.append)

    async def spawn(pid, argv, **kwargs):
        if pid == 0:
            raise ProcessLookupError("gone")
        return await asyncio.create_subprocess_exec(*argv, **kwargs)

    commands = [
        {"id": "ok", "pid": 1, "argv": ["true"]},
        {"id": "bad", "pid": 1, "argv": ["sh", "-c", "echo no such qdisc >&2; exit 2"]},
        {"id": "gone", "pid": 0, "argv": ["true"]},
    ]
    spec = {"mode": "commands", "commands": commands}
    assert asyncio.run(netns.commands(spec, asyncio.Event(), spawn)) == 0
    results = {e["p"]: (e["code"], e["output"]) for e in events if e["k"] == "result"}
    assert results["ok"] == (0, "") and results["bad"] == (2, "no such qdisc")
    assert results["gone"][0] == -2
    assert events[-1] == {"k": "done", "ok": 1, "failed": 2}


# Stands in for tcpdump: says it listens, writes a pcap, reports its counters
# on SIGUSR1 (one line, as tcpdump does) and its totals on SIGINT (a line each).
FAKE_TCPDUMP = r"""
import os, signal, sys, time
n = [0]
def report(*_):
    sys.stderr.write(f"tcpdump: {n[0]} packets captured, {n[0]} packets received by "
                     "filter, 1 packet dropped by kernel\n")
    sys.stderr.flush()
def stop(*_):
    sys.stderr.write(f"{n[0]} packets captured\n{n[0]} packets received by filter\n"
                     "1 packet dropped by kernel\n")
    sys.stderr.flush()
    sys.exit(0)
signal.signal(signal.SIGUSR1, report)
signal.signal(signal.SIGINT, stop)
sys.stderr.write("tcpdump: listening on eth0, link-type EN10MB (Ethernet)\n")
sys.stderr.write("some warning\n")
sys.stderr.flush()
with open(os.path.join(sys.argv[1], "20260101T000000.pcap"), "wb") as fh:
    fh.write(b"x" * 100)
while True:
    n[0] += 1
    time.sleep(0.02)
"""


def test_tcpdump_counters():
    # Its totals at exit, one per line.
    assert netns.tcpdump_counters("12 packets captured") == {"captured": 12}
    assert netns.tcpdump_counters("1 packet dropped by kernel") == {"dropped": 1}
    assert netns.tcpdump_counters("30 packets received by filter") == {"received": 30}
    # Its SIGUSR1 report: all three on one line.
    assert netns.tcpdump_counters(
        "tcpdump: 10204 packets captured, 10206 packets received by filter, "
        "3 packets dropped by kernel"
    ) == {"captured": 10204, "received": 10206, "dropped": 3}
    assert netns.tcpdump_counters("tcpdump: listening on eth0") == {}
    assert netns.tcpdump_counters("tcpdump: eth9: No such device exists") == {}


def test_capture_mode_runs_one_tcpdump_per_point(tmp_path, monkeypatch):
    # Each point's tcpdump writes into its own directory; the helper reports
    # readiness, periodic counters + directory usage, a point that could not
    # start, and stops them all on a stop.
    events: list[dict] = []
    monkeypatch.setattr(netns, "emit", events.append)

    async def spawn(pid, argv, **kwargs):
        if argv[0] == "refused":
            raise PermissionError("setns refused")
        return await asyncio.create_subprocess_exec(
            sys.executable, "-c", FAKE_TCPDUMP, argv[-1], **kwargs
        )

    d1 = tmp_path / "pcaps" / "office" / "pc1-eth0"
    spec = {
        "mode": "capture",
        "stats_every_s": 0.3,
        "grace_s": 3,
        "points": [
            {"id": "p1", "pid": 1, "dir": str(d1), "argv": ["tcpdump", str(d1)]},
            {"id": "p2", "pid": 1, "dir": str(tmp_path / "p2"), "argv": ["refused"]},
        ],
    }

    async def main() -> int:
        stop = asyncio.Event()
        task = asyncio.ensure_future(netns.capture(spec, stop, spawn))
        await asyncio.sleep(1.5)
        stop.set()
        return await task

    assert asyncio.run(main()) == 0
    kinds = [e["k"] for e in events]
    assert any(e["k"] == "ready" and e["p"] == "p1" for e in events)
    assert any(e["k"] == "err" and e["p"] == "p1" and e["line"] == "some warning" for e in events)
    assert {e["p"]: e["code"] for e in events if e["k"] == "exit"} == {"p2": -2, "p1": 0}
    stats = [e for e in events if e["k"] == "stats"]
    assert len(stats) >= 2
    # The SIGUSR1 reports count while it runs, and are not taken for errors.
    assert stats[0]["points"]["p1"][0] > 0
    assert not any(e["k"] == "err" and "packets captured" in e["line"] for e in events)
    packets, dropped, size, files = stats[-1]["points"]["p1"]
    assert packets > 0 and dropped == 1 and size == 100 and files == 1
    assert stats[-1]["points"]["p2"] == [0, 0, 0, 0]
    assert kinds[-1] == "done" and kinds[-2] == "stats"
    assert d1.is_dir()


def _cgroup(root: Path, rel: str, pid: int, usage: int, mem: int) -> None:
    d = root / rel
    d.mkdir(parents=True)
    (d / "cpu.stat").write_text(f"usage_usec {usage}\nuser_usec 1\n")
    (d / "memory.current").write_text(f"{mem}\n")
    (d / "memory.stat").write_text("anon 10\ninactive_file 4096\n")
    (d / "memory.max").write_text("max\n")
    (d / "pids.current").write_text("2\n")
    (d / "memory.events").write_text("low 0\noom 0\noom_kill 1\n")
    (d / "cgroup.procs").write_text(f"{pid}\n{pid + 1}\n")


def test_full_sweep_over_a_fake_host(tmp_path):
    proc, cg = tmp_path / "proc", tmp_path / "cgroup"
    (proc / "pressure").mkdir(parents=True)
    (proc / "stat").write_text(PROC_STAT)
    (proc / "meminfo").write_text(MEMINFO)
    (proc / "loadavg").write_text("0.50 0.25 0.10 1/200 999\n")
    (proc / "pressure" / "memory").write_text(PSI)
    stat_fields = ["S"] + ["0"] * 10 + ["100", "50"] + ["0"] * 8 + ["1000"] + ["0"] * 20
    for pid, comm in (
        (10, "dockerd"),
        (11, "containerd-shim"),
        (12, "containerd-shim"),
        (13, "bash"),
    ):
        (proc / str(pid) / "net").mkdir(parents=True)
        (proc / str(pid) / "stat").write_text(f"{pid} ({comm}) " + " ".join(stat_fields))
        (proc / str(pid) / "net" / "dev").write_text(NET_DEV)
    a, b = "a" * 64, "b" * 64
    _cgroup(cg, f"docker/{a}", 11, 5000, 2_000_000)  # cgroupfs driver (Docker Desktop)
    _cgroup(cg, f"system.slice/docker-{b}.scope", 12, 7000, 3_000_000)  # systemd
    (cg / "docker" / "not-a-container").mkdir()

    line = collect.sweep(str(cg), str(proc))
    json.dumps(line)  # serialisable as printed
    assert line["v"] == 1 and set(line["c"]) == {"a" * 12, "b" * 12}
    assert line["c"]["a" * 12][:6] == [5000, 2_000_000, 4096, None, 2, 1]
    assert set(line["c"]["a" * 12][6]) == {"eth0", "eth1"}
    assert line["host"]["cpu"][3] == 205565 and line["host"]["load"] == [0.5, 0.25, 0.1]
    assert line["host"]["psi"]["memory"]["some"] == [1.23, 1077691]
    assert line["host"]["procs"] == 4
    page = line["page"]
    assert line["infra"] == {
        "dockerd": [1, 1000 * page, 150],
        "containerd-shim": [2, 2000 * page, 300],
    }


def test_procs_sweep_lists_what_started_after_a_containers_boot(tmp_path):
    proc, cg = tmp_path / "proc", tmp_path / "cgroup"
    proc.mkdir()
    (proc / "stat").write_text(PROC_STAT + "btime 1700000000\n")

    def process(pid, comm, ppid, start, cmdline):
        fields = ["S", str(ppid)] + ["0"] * 17 + [str(start)] + ["0"] * 20
        (proc / str(pid)).mkdir()
        (proc / str(pid) / "stat").write_text(f"{pid} ({comm}) " + " ".join(fields))
        (proc / str(pid) / "cmdline").write_bytes(cmdline)

    tck = os.sysconf("SC_CLK_TCK")
    process(11, "bash", 7, 1000, b"/bin/bash\0/startup.sh\0")  # the container's first
    process(12, "sshd", 11, 1000 + tck, b"sshd\0")  # part of its boot
    process(30, "bash", 7, 1000 + 60 * tck, b"bash\0-il\0")  # a terminal, later
    process(31, "zeek", 30, 1000 + 70 * tck, b"zeek\0-i\0eth0\0" + b"x" * 400)
    a = "a" * 64
    _cgroup(cg, f"docker/{a}", 11, 5000, 2_000_000)
    (cg / "docker" / a / "cgroup.procs").write_text("11\n12\n30\n31\n99\n")  # 99 just exited

    assert len(collect.sweep(str(cg), str(proc), infra=False)["c"]["a" * 12]) == 7
    line = collect.sweep(str(cg), str(proc), infra=False, procs=True)
    json.dumps(line)
    assert line["btime"] == 1700000000
    parent, rows = line["c"]["a" * 12][7]
    assert parent == 7
    assert [r[:4] for r in rows] == [
        [30, 7, 1000 + 60 * tck, "bash"],
        [31, 30, 1000 + 70 * tck, "zeek"],
    ]
    assert rows[0][4] == "bash -il"
    assert rows[1][4].startswith("zeek -i eth0 x") and len(rows[1][4]) == collect.CMDLINE_MAX


@pytest.mark.parametrize("missing", ["docker", "system.slice"])
def test_container_dirs_tolerate_missing_trees(tmp_path, missing):
    (tmp_path / ("system.slice" if missing == "docker" else "docker")).mkdir()
    assert collect.container_dirs(str(tmp_path)) == {}


def test_the_collector_reads_dockers_disk(tmp_path):
    total, available = collect.read_disk(str(tmp_path))
    assert total > 0 and 0 <= available <= total
    assert collect.read_disk(str(tmp_path / "missing")) is None
