"""Which node an IP address belongs to (pure).

Flows carry addresses; labels and the dataset's ``src_node``/``dst_node``
columns need nodes. The deployed plan's links name every interface address
(``EngineState.links`` endpoints); the topology adds what the plan does not
carry as an interface (a switch's management address on its bridge, a host
whose address only the topology names, a multi-homed device's legs). An
address two nodes claim is a conflict: it maps to no node.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from typing import Any

from domain.topology import interfaces_of, iter_containers


@dataclass(frozen=True)
class Address:
    ip: str
    node_id: str
    name: str
    machine: str = ""
    interface: str = ""
    source: str = "plan"  # plan | topology

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _norm(ip: Any) -> str | None:
    if not ip:
        return None
    text = str(ip).strip().split("/", 1)[0]
    try:
        return str(ipaddress.ip_address(text))
    except ValueError:
        return None


def address_map(
    links: list[dict[str, Any]], data: dict[str, Any], nodes: dict[str, str]
) -> list[Address]:
    """Every (ip, node) the lab knows of: the plan's interfaces first, then
    the topology's addresses the plan did not list. ``nodes`` (node id →
    machine) limits it to deployed nodes."""
    names = {c.get("id"): str(c.get("name") or c.get("id")) for _, _, c in iter_containers(data)}
    out: list[Address] = []
    seen: set[tuple[str, str]] = set()

    def add(addr: Address) -> None:
        key = (addr.ip, addr.node_id)
        if key not in seen:
            seen.add(key)
            out.append(addr)

    for link in links or []:
        for ep in link.get("endpoints") or []:
            ip = _norm(ep.get("ip"))
            node = ep.get("node")
            if ip and node in nodes:
                add(
                    Address(
                        ip=ip,
                        node_id=node,
                        name=names.get(node, node),
                        machine=str(ep.get("machine_name") or nodes.get(node, "")),
                        interface=str(ep.get("interface") or ""),
                    )
                )
    for _, _, c in iter_containers(data):
        node = c.get("id")
        if node not in nodes:
            continue
        for ip in [c.get("ip"), *(leg.get("ip") for leg in interfaces_of(c))]:
            if ip := _norm(ip):
                add(
                    Address(
                        ip=ip,
                        node_id=node,
                        name=names.get(node, node),
                        machine=nodes.get(node, ""),
                        source="topology",
                    )
                )
    return out


class AddressBook:
    """Lookups over an address map."""

    def __init__(self, addresses: Iterable[Address | dict[str, Any]]) -> None:
        self.addresses = [a if isinstance(a, Address) else Address(**a) for a in addresses]
        owners: dict[str, set[str]] = {}
        self._names: dict[str, str] = {}
        self._ips: dict[str, set[str]] = {}
        for a in self.addresses:
            owners.setdefault(a.ip, set()).add(a.node_id)
            self._names.setdefault(a.node_id, a.name)
            self._ips.setdefault(a.node_id, set()).add(a.ip)
        self.conflicts = {ip: nodes for ip, nodes in owners.items() if len(nodes) > 1}
        self._node = {ip: next(iter(n)) for ip, n in owners.items() if len(n) == 1}

    def node_of(self, ip: str | None) -> str | None:
        if not ip:
            return None
        return self._node.get(ip) or self._node.get(_norm(ip) or "")

    def name_of(self, node_id: str | None) -> str:
        return self._names.get(node_id or "", "") if node_id else ""

    def ips_of(self, node_id: str) -> set[str]:
        return set(self._ips.get(node_id, set()))

    def nodes(self) -> list[str]:
        return list(self._ips)
