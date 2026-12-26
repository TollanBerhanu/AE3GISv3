"""Everyday traffic: who talks to whom, how often, and what came back (pure).

Senders ask the services that really run on the receivers (web pages, DNS
lookups, Modbus reads) at a pace, the way people and SCADA masters do; the
driver's image plays them (``tools/nettools/ae3gis_everyday.py``, which says
what each service asks and why its gaps look as they do). There is only a
client end: nothing is started on a receiver, and one that does not answer is
reported by name, never fatal.

Every sender talks to every receiver, each pair a flow of its own
(``generator: everyday``) with its own seed, so a pair's pattern does not
depend on which other pairs run. A run's average request rate is held under
``MAX_RATE``: past it every gap is stretched by the same factor
(``stretch``), known before the start, so a seed still repeats a run.
"""

from __future__ import annotations

import json
import re
from collections import deque
from collections.abc import Callable
from statistics import median
from typing import Any

from domain.topology import iter_containers

GENERATOR = "everyday"
PROC = "everyday"  # the driver process playing every flow

# Average seconds between a pair's page views, lookups or polling rounds, and
# about how many requests each of those makes.
PACES: dict[str, dict[str, float]] = {
    "web": {"quiet": 60, "normal": 15, "busy": 3},
    "dns": {"quiet": 30, "normal": 8, "busy": 1},
    "modbus": {"quiet": 10, "normal": 2, "busy": 0.5},
}
REQUESTS = {"web": 3, "dns": 1, "modbus": 3}
PORTS = {"web": 80, "dns": 53, "modbus": 502}
WORDS = {"web": "web server", "dns": "DNS server", "modbus": "Modbus device"}
MAX_RATE = 150.0  # requests a second, all pairs together
MAX_NAMES = 256  # of the lab's nodes, for lookups
VIEW_LIMIT = 200  # pairs in live messages and on the job row


def is_everyday(flow: dict[str, Any]) -> bool:
    return flow.get("generator") == GENERATOR


def expand(
    items: list[dict[str, Any]],
    pick: Callable[[Any], list[str]],
    port_of: Callable[[str, str], int],
) -> list[dict[str, Any]]:
    """The flows ``items`` make: every sender to every receiver but itself.
    ``port_of(node, service)``: where the receiver serves it."""
    flows: list[dict[str, Any]] = []
    for item in items:
        service, seed = item["service"], item.get("seed") or 0
        pairs = [(a, b) for a in pick(item["senders"]) for b in pick(item["receivers"]) if a != b]
        for n, (client, server) in enumerate(pairs, 1):
            flows.append(
                {
                    "id": f"{item['id']}.{n}",
                    "generator": GENERATOR,
                    "pattern": item["id"],
                    "client": client,
                    "server": server,
                    "service": service,
                    "protocol": "udp" if service == "dns" else "tcp",
                    "port": port_of(server, service),
                    "every_s": PACES[service][item.get("pace") or "normal"],
                    "seed": f"{seed}:{client}:{server}:{service}",
                }
            )
    return flows


def stretch(flows: list[dict[str, Any]]) -> float:
    """How much slower than asked the run goes, to stay under ``MAX_RATE`` (1: not)."""
    rate = sum(REQUESTS[f["service"]] / f["every_s"] for f in flows)
    return max(1.0, rate / MAX_RATE)


def hostname(name: str) -> str:
    return re.sub(r"[^a-z0-9-]+", "-", name.lower()).strip("-")[:63].strip("-")


def lab_names(data: dict[str, Any]) -> list[list[str]]:
    """``[host name, address]`` of the lab's nodes: what lookups ask for."""
    out = [
        [hostname(str(c.get("name") or c.get("id"))), str(c.get("ip") or "").strip()]
        for _, _, c in iter_containers(data or {})
    ]
    return [x for x in out if x[0] and x[1]][:MAX_NAMES]


def spec(
    flows: list[dict[str, Any]],
    pids: dict[str, int],
    names: list[list[str]],
    duration: int | None,
) -> dict[str, Any]:
    """What ``ae3gis-everyday`` plays."""
    slower = stretch(flows)
    return {
        "duration_s": duration,
        "names": names if any(f["service"] == "dns" for f in flows) else [],
        "flows": [
            {
                "id": f["id"],
                "pid": pids[f["client"]],
                "address": f["server_address"],
                "port": f["port"],
                "service": f["service"],
                "every_s": round(f["every_s"] * slower, 3),
                "seed": f["seed"],
            }
            for f in flows
        ],
    }


def problem(why: str, service: str, port: int) -> str:
    """Why a receiver did not answer, in words."""
    if why == "refused":
        return f"nothing listens on port {port}"
    if why == "unreachable":
        return "it can't be reached"
    if why == "closed":
        return f"port {port} closed the connection without answering"
    if why == "other":
        return f"what listens on port {port} is not a {WORDS[service]}"
    return f"no reply from port {port}"


class Pair:
    """One flow's requests so far."""

    def __init__(self, flow: dict[str, Any]) -> None:
        self.flow = flow
        self.requests = 0
        self.answered = 0
        self.bytes = 0
        self.ms: deque[float] = deque(maxlen=500)
        self.why: str | None = None  # the last request's trouble, if it had any

    @property
    def problem(self) -> str | None:
        return self.why and problem(self.why, self.flow["service"], self.flow["port"])

    def add(self, req: dict[str, Any]) -> None:
        self.requests += 1
        if req.get("ok"):
            self.answered += 1
            self.bytes += int(req.get("bytes") or 0)
            self.ms.append(float(req.get("ms") or 0))
            self.why = None
        else:
            self.why = str(req.get("why") or "timeout")

    def view(self) -> dict[str, Any]:
        return {
            "id": self.flow["id"],
            "client": self.flow["client"],
            "server": self.flow["server"],
            "service": self.flow["service"],
            "port": self.flow["port"],
            "requests": self.requests,
            "answered": self.answered,
            "bytes": self.bytes,
            "ms": round(median(self.ms), 2) if self.ms else None,
            "problem": self.problem,
        }


class Tally:
    """Every pair's requests, from ``ae3gis-everyday``'s lines, and its
    connections: ``read`` returns a connection once, when it is over."""

    def __init__(self, flows: list[dict[str, Any]]) -> None:
        self.pairs = {f["id"]: Pair(f) for f in flows if is_everyday(f)}
        self._open: dict[int, dict[str, Any]] = {}

    def read(self, line: str) -> dict[str, Any] | None:
        """Count one line; the connection it ends, if it ends one."""
        try:
            row = json.loads(line)
        except ValueError:
            return None
        kind = row.get("e") if isinstance(row, dict) else None
        if kind == "req" and row.get("f") in self.pairs:
            self.pairs[row["f"]].add(row)
        elif kind == "conn" and row.get("f") in self.pairs:
            self._open[row["n"]] = row
        elif kind == "closed" and row.get("n") in self._open:
            return {**self._open.pop(row["n"]), "end": row.get("end")}
        return None

    def still_open(self) -> list[dict[str, Any]]:
        """Connections that never said they closed (the helper was killed)."""
        out, self._open = list(self._open.values()), {}
        return out

    def views(self, limit: int | None = VIEW_LIMIT) -> list[dict[str, Any]]:
        """Per pair, in order; past ``limit`` the ones with trouble first."""
        pairs = list(self.pairs.values())
        if limit is not None and len(pairs) > limit:
            pairs = sorted(pairs, key=lambda p: p.why is None)[:limit]
        return [p.view() for p in pairs]

    def silent(self) -> dict[str, str]:
        """Receivers that answered no one, and why: ``{node: problem}``."""
        out: dict[str, str] = {}
        answered = {p.flow["server"] for p in self.pairs.values() if p.answered}
        for p in self.pairs.values():
            if p.requests and p.problem and p.flow["server"] not in answered:
                out.setdefault(p.flow["server"], p.problem)
        return out

    def requests(self) -> int:
        return sum(p.requests for p in self.pairs.values())


def silent_text(silent: dict[str, str], name_of: Callable[[str], str]) -> str:
    """``"web-1 did not answer: nothing listens on port 80"``, for up to three."""
    parts = [f"{name_of(n)} did not answer: {why}" for n, why in list(silent.items())[:3]]
    more = len(silent) - 3
    return "; ".join(parts) + (f"; and {more} more" if more > 0 else "")
