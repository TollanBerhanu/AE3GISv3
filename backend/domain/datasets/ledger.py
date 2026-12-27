"""The activity ledger: what a recording ran, where and when (pure).

A recording appends one JSON object per line to ``ledger.ndjson`` as things
happen (epoch seconds ``t``, the same clock as the pcaps' timestamps: every
container on a Docker host shares the host kernel's clock):

- ``{"e": "block", "block", "state": "start"|"end", "t", "status"?}``
- ``{"e": "proc", "block", "proc", "node", "command", "state": "start"|"end",
  "t", "exit"?, "status"?, "note"?}``: one command in a node (a block's command, a
  step, one end of an iperf3 flow)
- ``{"e": "conn", "block", "flow", "protocol", "role", "client_node",
  "server_node", "client_ip", "client_port", "server_ip", "server_port",
  "start"?, "end"?}``: a connection a traffic block made (iperf3 names them;
  everyday traffic also says when each opened and closed, as its ports may be
  used again by something else)
- ``{"e": "skipped", "block", "reason"}``: a block that never started

``fold`` turns the lines into intervals; an interval still open when the
recording ended closes at its end with status ``unknown``.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from sys import intern
from typing import Any


@dataclass
class ProcRecord:
    block: str
    proc: str
    node: str
    command: str = ""
    start: float | None = None
    end: float | None = None
    exit: int | None = None
    status: str | None = None
    note: str = ""


@dataclass
class BlockRecord:
    id: str
    start: float | None = None
    end: float | None = None
    status: str | None = None
    skipped: str | None = None
    procs: list[ProcRecord] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class Conn:
    block: str
    flow: str
    protocol: str  # tcp | udp
    role: str  # control | data
    client_node: str
    server_node: str
    client_ip: str
    client_port: int | None
    server_ip: str
    server_port: int
    # Epoch seconds it was open, where known; None: any time in its block.
    start: float | None = None
    end: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"e": "conn", **{k: v for k, v in asdict(self).items() if v is not None}}


@dataclass
class Ledger:
    blocks: dict[str, BlockRecord] = field(default_factory=dict)
    conns: list[Conn] = field(default_factory=list)

    def procs(self) -> list[ProcRecord]:
        return [p for b in self.blocks.values() for p in b.procs]

    def to_dict(self) -> dict[str, Any]:
        return {
            "blocks": [asdict(b) for b in self.blocks.values()],
            "conns": [asdict(c) for c in self.conns],
        }


def fold(events: list[dict[str, Any]], *, ended_at: float | None = None) -> Ledger:
    """Intervals from ledger lines, in order. ``ended_at`` closes what is
    still open (the recording's end)."""
    led = Ledger()
    procs: dict[tuple[str, str], ProcRecord] = {}

    def block(bid: str) -> BlockRecord:
        return led.blocks.setdefault(bid, BlockRecord(id=bid))

    for evt in events:
        kind = evt.get("e")
        bid = str(evt.get("block") or "")
        if kind == "block":
            b = block(bid)
            if evt.get("state") == "start":
                b.start = evt.get("t")
            else:
                b.end = evt.get("t")
                b.status = evt.get("status") or "ok"
        elif kind == "proc":
            key = (bid, str(evt.get("proc")))
            p = procs.get(key)
            if p is None:
                p = ProcRecord(block=bid, proc=key[1], node=str(evt.get("node") or ""))
                procs[key] = p
                block(bid).procs.append(p)
            if evt.get("command"):
                p.command = str(evt["command"])
            if evt.get("state") == "start":
                p.start = evt.get("t") if p.start is None else min(p.start, evt.get("t"))
            else:
                p.end = evt.get("t")
                p.exit = evt.get("exit")
                p.status = evt.get("status") or ("ok" if evt.get("exit") == 0 else "failed")
                p.note = str(evt.get("note") or "")
        elif kind == "conn":
            # Interned: a day of everyday traffic is many connections of few pairs.
            led.conns.append(
                Conn(
                    block=intern(bid),
                    flow=intern(str(evt.get("flow") or "")),
                    protocol=intern(str(evt.get("protocol") or "tcp")),
                    role=intern(str(evt.get("role") or "data")),
                    client_node=intern(str(evt.get("client_node") or "")),
                    server_node=intern(str(evt.get("server_node") or "")),
                    client_ip=intern(str(evt.get("client_ip") or "")),
                    client_port=evt.get("client_port"),
                    server_ip=intern(str(evt.get("server_ip") or "")),
                    server_port=int(evt.get("server_port") or 0),
                    start=evt.get("start"),
                    end=evt.get("end"),
                )
            )
        elif kind == "skipped":
            block(bid).skipped = str(evt.get("reason") or "skipped")
    if ended_at is not None:
        for b in led.blocks.values():
            if b.start is not None and b.end is None:
                b.end, b.status = ended_at, "unknown"
            for p in b.procs:
                if p.start is not None and p.end is None:
                    p.end, p.status = ended_at, "unknown"
    return led


def conns_from_iperf(
    *,
    block: str,
    flow: dict[str, Any],
    client_start: dict[str, Any] | None,
    server_start: dict[str, Any] | None,
) -> list[Conn]:
    """The connections of one iperf3 flow, from its two ``start`` payloads:
    the data streams (``connected`` on the client) and the control connection
    (``accepted_connection`` on the server, always TCP)."""
    out: list[Conn] = []
    protocol = "udp" if flow.get("protocol") == "udp" else "tcp"
    server_ip = str(flow.get("server_address") or "")
    port = int(flow.get("port") or 0)
    base = {
        "block": block,
        "flow": str(flow.get("id") or ""),
        "client_node": str(flow.get("client") or ""),
        "server_node": str(flow.get("server") or ""),
    }
    for c in (client_start or {}).get("connected") or []:
        out.append(
            Conn(
                **base,
                protocol=protocol,
                role="data",
                client_ip=str(c.get("local_host") or ""),
                client_port=c.get("local_port"),
                server_ip=str(c.get("remote_host") or server_ip),
                server_port=int(c.get("remote_port") or port),
            )
        )
    accepted = (server_start or {}).get("accepted_connection") or {}
    if accepted:
        out.append(
            Conn(
                **base,
                protocol="tcp",
                role="control",
                client_ip=str(accepted.get("host") or ""),
                client_port=accepted.get("port"),
                server_ip=server_ip,
                server_port=port,
            )
        )
    return out


def conn_from_everyday(*, block: str, flow: dict[str, Any], row: dict[str, Any]) -> Conn:
    """A connection of everyday traffic, from ``ae3gis-everyday``'s own report."""
    src, dst = row.get("src") or ["", None], row.get("dst") or ["", 0]
    return Conn(
        block=block,
        flow=str(flow["id"]),
        protocol=str(row.get("proto") or "tcp"),
        role="data",
        client_node=str(flow["client"]),
        server_node=str(flow["server"]),
        client_ip=str(src[0]),
        client_port=src[1],
        server_ip=str(dst[0]),
        server_port=int(dst[1]),
        start=row.get("start"),
        end=row.get("end"),
    )
