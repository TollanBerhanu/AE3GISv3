"""The network of a simulated lab: which way a packet goes, and whether it gets there.

Built from the lab plan, like the real one, and changed by what is typed in the
devices. So ``ping``, ``traceroute`` and ``curl`` follow the addresses and routes
as they are, and a wrong route fails the way it would in a real lab.
"""

from __future__ import annotations

import random
import re
import time
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from ipaddress import IPv4Address, IPv4Interface, IPv4Network

from domain.plan import LabPlan, NodePlan

MAX_HOPS = 30
LINK_MS = 0.04  # one virtual link, one way
# A link counts as busy for this long after the last packet, so that one a second
# is one steady movement.
LINGER_S = 1.5
_ROUTE = re.compile(r"ip route (?:add|replace) (\S+) via (\S+)")


@dataclass
class Iface:
    name: str
    segment: str | None = None  # the link it is on
    addresses: list[IPv4Interface] = field(default_factory=list)
    up: bool = True
    bridge: str | None = None
    mac: str = ""


@dataclass
class Route:
    to: IPv4Network
    via: IPv4Address


@dataclass
class Host:
    """A device as the network sees it."""

    id: str
    name: str
    forwards: bool
    bridges: bool
    ifaces: dict[str, Iface]
    routes: list[Route]

    def owns(self, address: IPv4Address) -> bool:
        return any(a.ip == address for i in self.ifaces.values() if i.up for a in i.addresses)

    def connected(self) -> list[tuple[IPv4Network, Iface, IPv4Address]]:
        return [(a.network, i, a.ip) for i in self.ifaces.values() if i.up for a in i.addresses]

    def lookup(self, address: IPv4Address) -> tuple[Iface, IPv4Address, IPv4Address] | None:
        """Out of which interface, to which neighbour, and from which address."""
        best: tuple[int, Iface, IPv4Address, IPv4Address] | None = None
        connected = self.connected()
        for net, iface, mine in connected:
            if address in net and (best is None or net.prefixlen > best[0]):
                best = (net.prefixlen, iface, address, mine)
        for route in self.routes:
            if address not in route.to or (best is not None and route.to.prefixlen <= best[0]):
                continue
            leg = next(((i, mine) for net, i, mine in connected if route.via in net), None)
            if leg is not None:
                best = (route.to.prefixlen, leg[0], route.via, leg[1])
        return best[1:] if best else None


@dataclass
class Way:
    """One way from a device to an address."""

    # "" when it arrives; else "no_route" | "no_neighbour" | "dropped", at ``where``.
    problem: str = ""
    where: str = ""
    # Each device after the first, with the address the packet reached it at.
    hops: list[tuple[str, IPv4Address]] = field(default_factory=list)
    # (device, interface) each time a packet is put on a link.
    sent: list[tuple[str, str]] = field(default_factory=list)
    links: list[str] = field(default_factory=list)
    source: IPv4Address | None = None

    @property
    def ok(self) -> bool:
        return not self.problem


class Net:
    def __init__(self, plan: LabPlan) -> None:
        self.hosts = {n.id: _host(n) for n in plan.nodes}
        # What `tc` set on an interface: (device, interface) -> its netem words.
        self.conditions: dict[tuple[str, str], list[str]] = {}
        self._busy: dict[str, float] = {}  # link -> when it last carried something
        # Who listens on a link (captures): each gets every frame on it.
        self._taps: dict[str, list[Callable[[bytes], None]]] = defaultdict(list)

    # ── on one link and the switches beside it ──
    def _wire(self, src: str, iface: Iface, to: IPv4Address) -> tuple[str, list, list] | None:
        """From an interface through the switches to whoever has ``to``: the device,
        and what was sent where."""
        start = [(src, m) for m in _ports(self.hosts[src], iface)]
        queue = deque((port, [port]) for port in start)
        seen = {p.segment for _, p in start}
        while queue:
            (_, port), path = queue.popleft()
            for host in self.hosts.values():
                for there in host.ifaces.values():
                    if there.segment != port.segment or not there.up:
                        continue
                    if (host.id, there.name) == (path[-1][0], port.name):
                        continue
                    answers = host.ifaces[there.bridge] if there.bridge else there
                    if answers.up and any(a.ip == to for a in answers.addresses):
                        return (
                            host.id,
                            [(h, p.name) for h, p in path],
                            [p.segment for _, p in path if p.segment],
                        )
                    if not host.bridges:
                        continue
                    for out in _ports(host, there):
                        if out.segment not in seen:
                            seen.add(out.segment)
                            queue.append(((host.id, out), [*path, (host.id, out)]))
        return None

    def way(self, src: str, to: IPv4Address) -> Way:
        here, way = self.hosts[src], Way()
        for _ in range(MAX_HOPS):
            if here.owns(to):
                if way.source is None:
                    way.source = to
                return way
            if here.id != src and not here.forwards:
                way.problem, way.where = "dropped", here.id
                return way
            leg = here.lookup(to)
            if leg is None:
                way.problem, way.where = "no_route", here.id
                return way
            iface, neighbour, mine = leg
            way.source = way.source or mine
            found = self._wire(here.id, iface, neighbour)
            if found is None:
                way.problem, way.where = "no_neighbour", here.id
                return way
            there, sent, links = found
            way.sent += sent
            way.links += links
            way.hops.append((there, neighbour))
            here = self.hosts[there]
        way.problem, way.where = "dropped", here.id
        return way

    def round_trip(self, src: str, to: IPv4Address) -> tuple[Way, Way | None]:
        """There, and back from whoever has the address (None: it never got there)."""
        there = self.way(src, to)
        if not there.ok or there.source is None:
            return there, None
        last = there.hops[-1][0] if there.hops else src
        return there, self.way(last, there.source)

    # ── time and loss ──
    def _netem(self, sent: tuple[str, str]) -> tuple[float, float, float]:
        """An interface's delay and jitter (ms) and loss (0..1)."""
        words = self.conditions.get(sent, [])
        delay = jitter = loss = 0.0
        for i, word in enumerate(words):
            if word == "delay":
                delay = _ms(words[i + 1])
                if i + 2 < len(words) and re.fullmatch(r"[\d.]+m?s", words[i + 2]):
                    jitter = _ms(words[i + 2])
            elif word == "loss":
                number = next((w for w in words[i + 1 : i + 3] if w.endswith("%")), "0%")
                loss = float(number[:-1]) / 100
        return delay, jitter, loss

    def send(self, *ways: Way) -> float | None:
        """A packet along these ways: how long it took in ms, or None when it was lost."""
        total = 0.0
        for way in ways:
            self.touch(way)
            for sent in way.sent:
                delay, jitter, loss = self._netem(sent)
                if loss and random.random() < loss:
                    return None
                total += (
                    delay + random.uniform(-jitter, jitter) + LINK_MS * random.uniform(0.8, 1.6)
                )
        return max(total, 0.02)

    # ── the live lab view ──
    def touch(self, way: Way) -> None:
        now = time.monotonic()
        for link in way.links:
            self._busy[link] = now

    def busy(self, link: str) -> bool:
        return time.monotonic() - self._busy.get(link, -LINGER_S) < LINGER_S

    # ── captures ──
    def tap(self, link: str, on_frame: Callable[[bytes], None]) -> Callable[[], None]:
        """Hear every frame on a link; call what it returns to stop."""
        self._taps[link].append(on_frame)
        return lambda: self._taps[link].remove(on_frame)

    def show(self, way: Way, *frames: bytes) -> None:
        for link in way.links:
            for on_frame in list(self._taps.get(link, ())):
                for frame in frames:
                    on_frame(frame)


def _ports(host: Host, iface: Iface) -> list[Iface]:
    """The interfaces a frame leaves by: itself, or its bridge's other ports."""
    if iface.segment is None:  # the bridge itself
        return [i for i in host.ifaces.values() if i.bridge == iface.name and i.up]
    if iface.bridge:
        return [i for i in host.ifaces.values() if i.bridge == iface.bridge and i.up]
    return [iface]


def _ms(text: str) -> float:
    return float(text[:-2]) if text.endswith("ms") else float(text.rstrip("s")) * 1000


def _host(n: NodePlan) -> Host:
    bridges = n.role == "switch"
    ifaces: dict[str, Iface] = {}
    for i in n.interfaces:
        here = Iface(i.name, i.collision_domain, bridge="br0" if bridges else None)
        here.mac = _mac(n.id, i.name)
        ifaces[i.name] = here
    if bridges:
        ifaces["br0"] = Iface("br0", mac=_mac(n.id, "br0"))
    for i in n.interfaces:
        if i.ip:
            at = ifaces["br0"] if bridges else ifaces[i.name]
            at.addresses.append(IPv4Interface(f"{i.ip}/{i.prefix_len or 24}"))
    routes = []
    for line in n.startup:
        for to, via in _ROUTE.findall(line):
            routes.append(Route(network(to), IPv4Address(via)))
    forwards = n.sysctls.get("net.ipv4.ip_forward") == "1"
    return Host(n.id, n.machine_name, forwards, bridges, ifaces, routes)


def network(text: str) -> IPv4Network:
    return IPv4Network("0.0.0.0/0" if text == "default" else text, strict=False)


def _mac(node: str, iface: str) -> str:
    rng = random.Random(f"{node}/{iface}")
    return ":".join(["02", *(f"{rng.randrange(256):02x}" for _ in range(5))])
