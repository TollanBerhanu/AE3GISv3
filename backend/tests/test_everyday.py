"""Everyday traffic: what the helper asks real servers (over loopback, no
namespaces), how a run expands and reports it, and that a dataset labels
exactly the connections it made."""

from __future__ import annotations

import asyncio
import json
import socket
import struct

import pytest

from domain.datasets.addressing import Address, AddressBook
from domain.datasets.labels import FlowView, Labeler, Rule, specs_from_blocks
from domain.datasets.ledger import Conn, conn_from_everyday, fold
from domain.datasets.recipe import RecipeError
from domain.traffic import everyday as ev
from services.traffic import driver_spec
from tests.test_datasets_activity import _expand
from tests.test_helper_scripts import _load

helper = _load("ae3gis_everyday")


class Home:
    """Sockets in this process's own namespace."""

    def socket(self, _pid, kind, family=socket.AF_INET):
        return socket.socket(family, kind)


def _flow(service, port, **over):
    base = {"id": "e1.1", "pid": 1, "address": "127.0.0.1", "port": port, "service": service}
    return {**base, "every_s": 0.05, "seed": "1:a:b", **over}


@pytest.fixture
def lines(monkeypatch):
    out: list[dict] = []
    monkeypatch.setattr(helper, "emit", out.append)
    return out


def _client(service, port, names=()):
    return helper.SERVICES[service](_flow(service, port), Home(), [list(n) for n in names])


# ── the helper against real sockets ──────────────────────────────────────

PAGE = b"""<html><link href="/s.css" rel=stylesheet><img src='logo.png'>
<a href="about.html">about</a> <a href="/stop_plc">stop</a> <a href="x.html?go=1">go</a>
<a href="http://elsewhere/y.html">out</a><script src="//cdn/z.js"></script></html>"""


async def _web_server(seen: list[bytes]):
    async def serve(reader, writer):
        while True:
            try:
                raw = await reader.readuntil(b"\r\n\r\n")
            except asyncio.IncompleteReadError:
                break
            seen.append(raw)
            path = raw.split()[1]
            if b"If-None-Match" in raw:
                writer.write(b'HTTP/1.1 304 Not Modified\r\nETag: "1"\r\n\r\n')
            elif path == b"/s.css":  # chunked
                writer.write(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n")
                writer.write(b"3\r\nabc\r\n0\r\n\r\n")
            else:
                body = PAGE if path in (b"/", b"/about.html") else b"png"
                kind = b"text/html" if body is PAGE else b"image/png"
                writer.write(
                    b'HTTP/1.1 200 OK\r\nETag: "1"\r\nContent-Type: %s\r\nContent-Length: %d\r\n\r\n%s'
                    % (kind, len(body), body)
                )
        writer.close()

    return await asyncio.start_server(serve, "127.0.0.1", 0)


def test_web_reads_pages_the_site_links_to_and_nothing_else(lines):
    seen: list[bytes] = []

    async def go():
        server = await _web_server(seen)
        web = _client("web", server.sockets[0].getsockname()[1])
        for _ in range(12):
            await web.act()
        server.close()
        return web

    web = asyncio.run(go())
    asked = {raw.split()[1] for raw in seen}
    # Never the query, the action, or another site.
    assert asked == {b"/", b"/about.html", b"/s.css", b"/logo.png"}
    assert all(raw.startswith(b"GET ") for raw in seen)
    assert web.pages == ["/", "/about.html"]
    reqs = [x for x in lines if x["e"] == "req"]
    assert len(reqs) == len(seen) == 12 * 3 and all(r["ok"] for r in reqs)
    assert {r["note"] for r in reqs} == {"200", "304"}  # what it had before is asked for again
    conns = [x for x in lines if x["e"] == "conn"]
    closed = {x["n"]: x["end"] for x in lines if x["e"] == "closed"}
    assert len(conns) == 12  # one connection per page view
    assert all(c["src"][1] and closed[c["n"]] >= c["start"] for c in conns)


def test_dns_asks_for_the_labs_names_and_takes_any_answer(lines):
    asked: list[bytes] = []

    class Server(asyncio.DatagramProtocol):
        def connection_made(self, transport):
            self.transport = transport

        def datagram_received(self, data, addr):
            asked.append(data)
            self.transport.sendto(data[:2] + b"\x81\x83" + data[4:], addr)  # NXDOMAIN

    async def go():
        loop = asyncio.get_running_loop()
        transport, _ = await loop.create_datagram_endpoint(Server, local_addr=("127.0.0.1", 0))
        dns = _client("dns", transport.get_extra_info("sockname")[1], [("web-1", "10.0.1.5")])
        for _ in range(40):
            await dns.act()
        transport.close()

    asyncio.run(go())
    reqs = [x for x in lines if x["e"] == "req"]
    assert {r["note"] for r in reqs} == {"no such name"} and all(r["ok"] for r in reqs)
    assert {r["what"] for r in reqs} == {
        "A web-1", "AAAA web-1", "PTR 5.1.0.10.in-addr.arpa",
    }  # fmt: skip
    assert asked[0][2:12] == struct.pack(">5H", 0x0100, 1, 0, 0, 0)
    assert {c["proto"] for c in lines if c["e"] == "conn"} == {"udp"}


def test_modbus_only_reads_and_drops_what_the_plc_refuses(lines):
    seen: list[tuple] = []

    async def serve(reader, writer):
        while True:
            try:
                tid, _, _, unit, code, start, count = struct.unpack(
                    ">3H2B2H", await reader.readexactly(12)
                )
            except asyncio.IncompleteReadError:
                break
            seen.append((code, start, count))
            if code == 4:
                pdu = bytes([0x84, 2])
            else:
                size = count * 2 if code == 3 else (count + 7) // 8
                pdu = bytes([code, size]) + bytes(size)
            writer.write(struct.pack(">3HB", tid, 0, len(pdu) + 1, unit) + pdu)
        writer.close()

    async def go():
        server = await asyncio.start_server(serve, "127.0.0.1", 0)
        modbus = _client("modbus", server.sockets[0].getsockname()[1])
        modbus.blocks = [(3, 0, 8), (4, 0, 2), (1, 8, 20)]
        for _ in range(30):
            await modbus.act()
        modbus.close()
        server.close()
        return modbus

    modbus = asyncio.run(go())
    assert {code for code, _, _ in seen} <= {1, 2, 3, 4}  # never a write
    assert modbus.blocks == [(3, 0, 8), (1, 8, 20)]
    assert seen.count((3, 0, 8)) >= 30 and seen.count((4, 0, 2)) < 5
    assert len([x for x in lines if x["e"] == "conn"]) == 1  # one connection, kept open
    assert all(r["ok"] for r in lines if r["e"] == "req")  # an exception is an answer


@pytest.mark.parametrize("service", ["web", "dns", "modbus"])
def test_nothing_listening_is_said_and_its_packets_are_accounted_for(lines, service):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    async def go():
        with pytest.raises(helper.NoAnswer):
            await _client(service, port, [("web-1", "10.0.1.5")]).act()

    asyncio.run(go())
    conn, closed, req = lines
    assert (conn["e"], closed["e"], req["e"]) == ("conn", "closed", "req")
    assert conn["src"][1] > 0 and conn["dst"] == ["127.0.0.1", port]
    assert not req["ok"] and req["why"] == "refused"


def test_something_else_on_the_port_is_not_an_answer(lines):
    async def go():
        async def ssh(reader, writer):
            writer.write(b"SSH-2.0-OpenSSH_9.7\r\n")
            await reader.readuntil(b"\r\n\r\n")
            writer.close()

        server = await asyncio.start_server(ssh, "127.0.0.1", 0)
        with pytest.raises(helper.NoAnswer):
            await _client("web", server.sockets[0].getsockname()[1]).act()
        server.close()

    asyncio.run(go())
    assert [x["why"] for x in lines if x["e"] == "req"] == ["other"]


def test_a_seed_repeats_the_moments_and_the_choices():
    def moments(service, seed):
        c = helper.SERVICES[service](_flow(service, 80, seed=seed, every_s=10), Home(), [])
        return [c.gap() for _ in range(2000)]

    for service in helper.SERVICES:
        assert moments(service, "1:a:b") == moments(service, "1:a:b") != moments(service, "2:a:b")
        gaps = moments(service, "1:a:b")
        assert 7 < sum(gaps) / len(gaps) < 13 and min(gaps) > 0 and max(gaps) <= 100
    # People come in bursts, a SCADA master does not.
    spread = lambda g: max(g) / min(g)  # noqa: E731
    assert spread(moments("web", "1:a:b")) > 10 and spread(moments("modbus", "1:a:b")) < 2


def test_a_dead_receiver_is_asked_ever_less_often(lines, monkeypatch):
    slept: list[float] = []

    async def go():
        loop = asyncio.get_running_loop()
        clock = [0.0]
        monkeypatch.setattr(loop, "time", lambda: clock[0])

        async def sleep(s):
            slept.append(s)
            clock[0] += s
            if len(slept) > 7:
                raise asyncio.CancelledError

        web = _client("web", 80)

        async def fail():
            raise helper.NoAnswer("refused")

        web.act = fail
        monkeypatch.setattr(helper.asyncio, "sleep", sleep)
        with pytest.raises(asyncio.CancelledError):
            await helper.play(web)

    asyncio.run(go())
    assert slept[1:] == pytest.approx([5, 10, 20, 40, 60, 60, 60])


# ── what a run asks of it ────────────────────────────────────────────────


def _pick(sel):
    return ["h1", "h2", "web"] if sel == "all" else list(sel)


def test_every_sender_gets_every_receiver_but_itself():
    item = {"id": "e1", "senders": "all", "receivers": ["web", "h1"], "service": "web",
            "pace": "busy", "seed": 7}  # fmt: skip
    flows = ev.expand([item], _pick, lambda n, s: 8080 if n == "web" else ev.PORTS[s])
    assert [(f["client"], f["server"], f["port"]) for f in flows] == [
        ("h1", "web", 8080), ("h2", "web", 8080), ("h2", "h1", 80), ("web", "h1", 80),
    ]  # fmt: skip
    assert flows[0]["seed"] == "7:h1:web:web" and flows[0]["every_s"] == 3
    # A pair keeps its pattern whoever else takes part.
    alone = ev.expand([{**item, "senders": ["h2"]}], _pick, lambda n, s: 80)
    assert alone[0]["seed"] == flows[1]["seed"]


def test_many_busy_senders_are_slowed_together():
    flows = [{"service": "dns", "every_s": 1.0}] * 300
    assert ev.stretch(flows) == 2 and ev.stretch(flows[:10]) == 1


def test_one_process_plays_every_pair():
    pick = lambda s: list(s)  # noqa: E731
    item = {"id": "e1", "senders": ["a", "b"], "receivers": ["c"], "service": "dns"}
    daily = ev.expand([item], pick, lambda n, s: ev.PORTS[s])
    load = {"id": "f1", "client": "a", "server": "c", "port": 5201}
    flows = [{**f, "server_address": "10.0.0.3"} for f in [load, *daily]]
    pids = {"a": 11, "b": 12, "c": 13}
    spec = driver_spec(flows, pids, duration=5, interval=1, ramp=0, names=[["c", "10.0.0.3"]])
    assert [p["id"] for p in spec["procs"]] == ["f1.s", "f1.c", "everyday"]
    assert spec["procs"][-1]["argv"][0] == "ae3gis-everyday"
    assert [(f["pid"], f["address"], f["port"]) for f in spec["everyday"]["flows"]] == [
        (11, "10.0.0.3", 53), (12, "10.0.0.3", 53),
    ]  # fmt: skip
    assert spec["everyday"]["duration_s"] == 5 and spec["everyday"]["names"] == [["c", "10.0.0.3"]]


def test_the_tally_names_receivers_that_never_answered():
    item = {"id": "e", "senders": ["a", "b"], "receivers": ["c", "d"], "service": "modbus"}
    tally = ev.Tally(ev.expand([item], lambda s: list(s), lambda n, s: 502))
    say = lambda **row: tally.read(json.dumps(row))  # noqa: E731
    say(e="req", f="e.1", ok=True, ms=4, bytes=20)  # a → c
    say(e="req", f="e.3", ok=False, why="timeout")  # b → c: the path, not the PLC
    say(e="req", f="e.2", ok=False, why="refused")  # a → d
    assert tally.silent() == {"d": "nothing listens on port 502"}
    assert ev.silent_text(tally.silent(), str.upper) == (
        "D did not answer: nothing listens on port 502"
    )
    assert tally.views()[0]["ms"] == 4 and tally.views()[0]["problem"] is None
    assert [v["id"] for v in tally.views(limit=2)] == ["e.2", "e.3"]  # trouble first
    row = {"e": "conn", "f": "e.1", "n": 1, "src": ["1.1.1.1", 9], "dst": ["2.2.2.2", 502]}
    assert say(**row, start=5) is None
    assert say(e="closed", f="e.1", n=1, end=7)["end"] == 7 and tally.still_open() == []
    say(**{**row, "n": 2}, start=8)
    assert [c["n"] for c in tally.still_open()] == [2]
    assert say(e="nonsense") is None and tally.read("not json") is None


# ── labels ───────────────────────────────────────────────────────────────

BOOK = AddressBook([Address(f"10.0.0.{i}", n, n) for i, n in enumerate(("hmi", "plc", "ws"), 1)])


def _labeler(conns, *, label="normal", rules=(), extra_blocks=(), extra_events=()):
    flow = {"id": "e.1", "generator": "everyday", "client": "hmi", "server": "plc", "port": 502}
    blocks = [{"id": "b1", "kind": "traffic", "label": label, "planned_flows": [flow]}]
    events = [
        {"e": "block", "block": "b1", "state": "start", "t": 100},
        *(c.to_dict() for c in conns),
        *extra_events,
        {"e": "block", "block": "b1", "state": "end", "t": 200},
    ]
    order = ["attack", "normal", "scada"]
    return Labeler(
        specs=specs_from_blocks([*blocks, *extra_blocks], order),
        ledger=fold(json.loads(json.dumps(events)), ended_at=210),
        book=BOOK,
        rules=list(rules),
    )


def _conn(port, start, end):
    row = {"f": "e.1", "proto": "tcp", "src": ["10.0.0.1", port], "dst": ["10.0.0.2", 502],
           "start": start, "end": end}  # fmt: skip
    return conn_from_everyday(
        block="b1", flow={"id": "e.1", "client": "hmi", "server": "plc"}, row=row
    )


def _seen(port, first, *, back=False):
    if back:
        return FlowView("10.0.0.2", "10.0.0.1", 502, port, 6, first, first + 1)
    return FlowView("10.0.0.1", "10.0.0.2", port, 502, 6, first, first + 1)


def test_only_its_own_connections_get_its_label():
    lab = _labeler([_conn(40001, 120, 150)], rules=[Rule("r", "scada", port=502, protocol=6)])
    assert lab.label(_seen(40001, 120.01)).label == "normal"
    assert lab.label(_seen(40001, 120.01)).tier == "exact"
    assert lab.label(_seen(40001, 140, back=True)).label == "normal"  # cut where files meet
    # The HMI's own polling of the same PLC, at the same time.
    assert lab.label(_seen(40002, 130)).label == "scada"
    # The same port, used again by something else later.
    assert lab.label(_seen(40001, 180)).label == "scada"
    assert lab.label(_seen(40001, 105)).label == "scada"


def test_a_connection_still_open_at_the_end_is_its_own():
    lab = _labeler([_conn(40001, 120, None)])
    assert lab.label(_seen(40001, 199)).label == "normal"


def test_another_activity_on_the_same_device_never_claims_it():
    attack = {"id": "b2", "kind": "command", "label": "attack"}
    ran = [
        {"e": "block", "block": "b2", "state": "start", "t": 100},
        {"e": "proc", "block": "b2", "proc": "p0", "node": "hmi", "state": "start", "t": 100},
    ]
    for label, expected in (("normal", "normal"), ("", "unlabeled")):
        lab = _labeler(
            [_conn(40001, 120, 150)], label=label, extra_blocks=[attack], extra_events=ran
        )
        assert lab.label(_seen(40001, 120)).label == expected
        assert lab.label(_seen(40009, 120)).label == "attack"


def test_conn_lines_without_times_still_read():
    old = Conn("b", "f", "tcp", "data", "a", "b", "1.1.1.1", 5, "2.2.2.2", 5201)
    assert "start" not in old.to_dict()
    assert fold([old.to_dict()]).conns == [old]


# ── the recipe ───────────────────────────────────────────────────────────


def test_an_everyday_item_becomes_a_traffic_block():
    item = {"kind": "everyday", "on": {"groups": ["office"]}, "to": {"groups": ["srv"]},
            "service": "dns", "pace": "quiet", "seed": 4, "label": "normal"}  # fmt: skip
    [block] = _expand([item])["blocks"]
    assert block["kind"] == "traffic" and block["timing"]["run"] == "until_end"
    [asked] = block["everyday"]
    assert (asked["service"], asked["pace"], asked["seed"]) == ("dns", "quiet", 4)
    assert "h3" not in asked["senders"]  # not deployed
    assert block["shown"] == "DNS lookups, quiet pace"
    [timed] = _expand([{**item, "stop": "after", "seconds": 30}])["blocks"]
    assert timed["timing"] == {"start": "after", "offset_s": 0.0, "run": "for", "seconds": 30.0}
    with pytest.raises(RecipeError):
        _expand([{**item, "to": {}}])
    with pytest.raises(RecipeError):
        _expand([{**item, "on": {"nodes": ["h1"]}, "to": {"nodes": ["h1"]}}])


# ── a run, end to end on the fake engine ─────────────────────────────────

V1 = "/api/v1"
WEB = {"id": "e1", "senders": ["hA"], "receivers": ["hB"], "service": "web"}


def _deployed(client, wait_jobs, topology):
    client.post(f"{V1}/topologies/{topology['id']}/deploy")
    wait_jobs()
    return topology["id"]


def test_a_run_counts_requests_and_names_who_did_not_answer(
    client, topology, wait_jobs, fake_engine
):
    fake_engine.fail_listen = {"hA"}
    tid = _deployed(client, wait_jobs, topology)
    body = {
        "duration_s": 2,
        "everyday": [WEB, {"id": "e2", "senders": "all", "receivers": ["hA"], "service": "modbus"}],
        "flows": [{"id": "f1", "client": "hA", "server": "hB"}],
    }
    r = client.post(f"{V1}/topologies/{tid}/traffic/runs", json=body)
    assert r.status_code == 202, r.text
    run = r.json()
    assert all(item["seed"] for item in run["everyday"])  # drawn, and told
    wait_jobs()
    done = client.get(f"{V1}/traffic/runs/{run['id']}").json()
    assert done["status"] == "succeeded", done["job"]["error"]
    pairs = {(p["client"], p["server"]): p for p in done["everyday_pairs"]}
    web = pairs[("hA", "hB")]
    assert web["service"] == "web" and web["port"] == 80 and web["problem"] is None
    assert web["requests"] == web["answered"] == 2 and web["bytes"] == 600 and web["ms"] == 1.5
    silent = pairs[("hB", "hA")]
    assert silent["answered"] == 0 and silent["problem"] == "nothing listens on port 502"
    # iperf3's numbers are its own.
    assert [f["id"] for f in done["result"]["flows"]] == ["f1"]
    assert done["result"]["totals"]["flows"] == 1 and "everyday" not in done["result"]
    [event] = [
        e
        for e in client.get(f"{V1}/topologies/{tid}/events").json()
        if e["type"] == "traffic.no_answer"
    ]
    assert event["message"] == "Host A did not answer: nothing listens on port 502"
    names = {a["name"] for a in client.get(f"{V1}/jobs/{run['id']}/artifacts").json()}
    assert "requests.ndjson" in names
    [listed] = client.get(f"{V1}/topologies/{tid}/traffic/runs").json()
    assert listed["everyday_pairs"] == [] and "everyday" not in listed["result"]


def test_no_one_answering_does_not_fail_the_run(client, topology, wait_jobs, fake_engine):
    fake_engine.fail_listen = {"hB"}
    tid = _deployed(client, wait_jobs, topology)
    run = client.post(
        f"{V1}/topologies/{tid}/traffic/runs", json={"duration_s": 1, "everyday": [WEB]}
    ).json()
    wait_jobs()
    done = client.get(f"{V1}/traffic/runs/{run['id']}").json()
    assert done["status"] == "succeeded" and done["everyday_pairs"][0]["answered"] == 0


def test_a_run_until_stopped_is_live_and_stops(client, topology, wait_jobs, fake_engine):
    fake_engine.traffic_interval = 0.02
    tid = _deployed(client, wait_jobs, topology)
    body = {"duration_s": None, "everyday": [{**WEB, "seed": 5}]}
    run = client.post(f"{V1}/topologies/{tid}/traffic/runs", json=body).json()
    assert run["everyday"][0]["seed"] == 5
    with client.websocket_connect(run["ws_path"]) as ws:
        assert ws.receive_json()["run"]["everyday_pairs"] is not None
        while (msg := ws.receive_json())["type"] != "status":
            pass
        assert msg["everyday"][0]["requests"] > 0
        assert client.get(f"{V1}/traffic/runs/{run['id']}").json()["everyday_pairs"][0]["requests"]
        client.post(f"{V1}/jobs/{run['id']}/stop")
        while ws.receive_json()["type"] != "end":
            pass
    wait_jobs()
    done = client.get(f"{V1}/traffic/runs/{run['id']}").json()
    assert done["status"] == "succeeded" and done["result"]["stopped_by"] == "user"
    assert fake_engine.helpers == {}


def test_refusals(client, topology, wait_jobs):
    tid = _deployed(client, wait_jobs, topology)
    post = lambda *items: client.post(  # noqa: E731
        f"{V1}/topologies/{tid}/traffic/runs", json={"everyday": list(items)}
    )
    assert post({**WEB, "receivers": ["hA"]}).json()["code"] == "no_flows"  # itself only
    assert post({**WEB, "service": "ssh"}).status_code == 422
    assert post(WEB, WEB).status_code == 422


def test_a_recording_writes_its_connections_and_who_was_silent(
    client, topology, wait_jobs, fake_engine, app
):
    fake_engine.fail_listen = {"hA"}
    tid = _deployed(client, wait_jobs, topology)
    item = {"kind": "everyday", "stop": "after", "seconds": 1, "service": "web"}
    recipe = {
        "name": "Baseline",
        "groups": [{"id": "a", "name": "A", "members": {"nodes": ["hA"]}}],
        "activity": [
            {**item, "on": {"nodes": ["hA"]}, "to": {"nodes": ["hB"]}, "label": "normal"},
            {**item, "on": {"nodes": ["hB"]}, "to": {"nodes": ["hA"]}, "start": "with"},
        ],
        "options": {"warmup_s": 0, "tail_s": 0},
    }
    r = client.post(
        f"{V1}/topologies/{tid}/datasets/recordings", json={"recipe": recipe, "auto_build": False}
    )
    assert r.status_code == 202, r.text
    wait_jobs()
    out = client.get(f"{V1}/datasets/recordings/{r.json()['id']}").json()
    assert out["status"] == "succeeded", out["job"]
    good, silent = out["result"]["blocks"]
    assert (good["status"], good["note"]) == ("ok", "")
    assert silent["status"] == "failed"
    assert silent["note"] == "Host A did not answer: nothing listens on port 80"
    path = app.state.artifacts.path(r.json()["id"], "ledger.ndjson")
    conns = [x for x in map(json.loads, path.read_text().splitlines()) if x["e"] == "conn"]
    assert {(c["block"], c["client_node"], c["server_port"]) for c in conns} == {
        ("a1-normal", "hA", 80), ("a2", "hB", 80),
    }  # fmt: skip
    assert all(c["client_port"] and c["end"] >= c["start"] for c in conns)
