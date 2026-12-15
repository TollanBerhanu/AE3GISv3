"""Capture groups (pure): who is in a group, where it captures, its filter.

A recipe's ``groups`` say what a recording captures. Each group is its own
part of the dataset (its own folder of pcaps and tables):

- **members**: the devices it holds. The union of hand-picked ``nodes``, every
  device of the ``subnets`` (a device with a leg in a subnet counts), of the
  ``sites``, of the ``types`` and of the Purdue ``purdue_levels``; then
  ``only_types`` keeps those types and ``exclude`` removes devices. ``links``
  are captured as they are, whatever the members.
- **listen**: ``devices`` captures every link a member is on, each once, at a
  member's end (a host before a router before a switch: a switch port carries
  what its host sends and receives); ``edge`` only the links where the group
  meets the rest of the network (one end a member, the other not): what goes
  in and out, never twice.
- **filter**: what tcpdump keeps (a BPF capture filter, compiled here: only,
  or all but, any of the protocol keys and ports; to or from the peers; raw
  text ANDed) and in which direction; peers are
  resolved to addresses when the recording starts, so a redeploy never leaves
  them stale. A Wireshark display filter (``display_filter``) is applied
  later, by the build.

Links are the deployed lab's (``EngineState.links``): one collision domain
per connection, so either end of a link sees all of it.
"""

from __future__ import annotations

import ipaddress
import re
from dataclasses import asdict, dataclass, field
from typing import Any

import catalog
from domain.datasets.addressing import AddressBook
from domain.links import Endpoint, endpoint
from domain.topology import interfaces_of, iter_containers, iter_subnets, sites

# Protocol keys → BPF (the editor offers the same keys as chips).
PROTOCOLS: dict[str, str] = {
    "tcp": "tcp",
    "udp": "udp",
    "icmp": "icmp or icmp6",
    "arp": "arp",
    "dns": "port 53",
    "http": "tcp port 80 or tcp port 8080",
    "https": "tcp port 443",
    "ssh": "tcp port 22",
    "telnet": "tcp port 23",
    "ftp": "tcp portrange 20-21",
    "smb": "tcp port 445",
    "rdp": "tcp port 3389",
    "ntp": "udp port 123",
    "snmp": "udp portrange 161-162",
    "modbus": "tcp port 502",
    "iec104": "tcp port 2404",
    "s7": "tcp port 102",
    "dnp3": "port 20000",
    "opcua": "tcp port 4840",
    "mqtt": "tcp port 1883",
    "ospf": "ip proto 89",
    "igmp": "igmp",
}

PURDUE_LEVELS = (5.0, 4.0, 3.5, 3.0, 2.0, 1.0, 0.0)
DEFAULT_PURDUE_LEVEL = 4.0
_ROLE_RANK = {"host": 0, "router": 1, "switch": 2}
_PORT = re.compile(r"^(\d{1,5})(?:-(\d{1,5}))?$")
CHUNK_PATTERN = "%Y%m%dT%H%M%S.pcap"
HEADERS_SNAPLEN = 128


class GroupError(ValueError):
    def __init__(self, message: str, code: str, **extra: Any) -> None:
        super().__init__(message)
        self.code = code
        self.extra = extra


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "group"


# ── the topology's devices ──────────────────────────────────────────────


def snap_level(x: float) -> float:
    return min(PURDUE_LEVELS, key=lambda lv: abs(lv - x))


def _own_level(c: dict[str, Any]) -> float | None:
    typ = str(c.get("type") or "")
    spec = catalog.image_spec(catalog.resolve_image(typ, c.get("image")))
    level = spec.purdueLevel if spec is not None else None
    if level is None:
        level = (catalog.get_type(typ) or {}).get("purdueLevel")
    return snap_level(float(level)) if level is not None else None


def subnet_level(subnet: dict[str, Any]) -> float:
    """A subnet's Purdue level: its own, else "DMZ" in its name, else the
    median level of its hosts, else L4 (as the editor's Purdue view)."""
    if isinstance(subnet.get("purdueLevel"), int | float):
        return snap_level(float(subnet["purdueLevel"]))
    if re.search(r"\bdmz\b", str(subnet.get("name") or ""), re.IGNORECASE):
        return 3.5
    levels = sorted(
        lv
        for c in subnet.get("containers") or []
        if catalog.role_for(str(c.get("type") or "")) == "host"
        and (lv := _own_level(c)) is not None
    )
    if not levels:
        return DEFAULT_PURDUE_LEVEL
    mid = len(levels) // 2
    return snap_level(levels[mid] if len(levels) % 2 else (levels[mid - 1] + levels[mid]) / 2)


@dataclass
class Device:
    id: str
    name: str
    type: str
    role: str
    site: str
    subnets: list[str] = field(default_factory=list)  # home first, then legs
    level: float = DEFAULT_PURDUE_LEVEL


def devices(data: dict[str, Any]) -> dict[str, Device]:
    """Every device of the topology, in topology order."""
    out: dict[str, Device] = {}
    for site, subnet, c in iter_containers(data):
        cid = str(c.get("id") or "")
        if not cid or cid in out:
            continue
        typ = str(c.get("type") or "")
        own = _own_level(c)
        out[cid] = Device(
            id=cid,
            name=str(c.get("name") or cid),
            type=typ,
            role=catalog.role_for(typ),
            site=str(site.get("id") or ""),
            subnets=[str(subnet.get("id") or "")]
            + [str(leg.get("subnetId")) for leg in interfaces_of(c) if leg.get("subnetId")],
            level=own if own is not None else subnet_level(subnet),
        )
    return out


# ── members ─────────────────────────────────────────────────────────────


def members(group: dict[str, Any], devs: dict[str, Device], data: dict[str, Any]) -> list[str]:
    """The group's devices, in topology order."""
    m = group.get("members") or {}
    nodes = set(m.get("nodes") or [])
    subnets = set(m.get("subnets") or [])
    sites = set(m.get("sites") or [])
    types = set(m.get("types") or [])
    levels = {snap_level(float(x)) for x in m.get("purdue_levels") or []}
    only = set(m.get("only_types") or [])
    exclude = set(m.get("exclude") or [])
    site_subnets = {
        str(sn.get("id")) for site, sn in iter_subnets(data) if str(site.get("id")) in sites
    }
    out = []
    for d in devs.values():
        picked = (
            d.id in nodes
            or bool(subnets & set(d.subnets))
            or d.site in sites
            or bool(site_subnets & set(d.subnets))
            or d.type in types
            or d.level in levels
        )
        if picked and (not only or d.type in only) and d.id not in exclude:
            out.append(d.id)
    return out


def check_refs(group: dict[str, Any], devs: dict[str, Device], data: dict[str, Any]) -> None:
    """Every device, subnet and site a group names must be in the topology."""
    m = group.get("members") or {}
    name = group.get("name") or "A group"
    subnet_ids = {str(sn.get("id")) for _, sn in iter_subnets(data)}
    site_ids = {str(s.get("id")) for s in sites(data)}
    for kind, known in (
        ("nodes", devs),
        ("exclude", devs),
        ("subnets", subnet_ids),
        ("sites", site_ids),
    ):
        for x in m.get(kind) or []:
            if x not in known:
                raise GroupError(
                    f"{name} names no {kind.rstrip('s') if kind != 'exclude' else 'device'} "
                    f"{x!r} of this topology",
                    "unknown_member",
                    group=group.get("id"),
                    member=x,
                )


# ── capture points ──────────────────────────────────────────────────────


@dataclass(frozen=True)
class Point:
    """One interface a group captures on, and the folder its chunks go to."""

    id: str  # <machine>-<interface>, unique in a lab
    group: str
    endpoint: Endpoint
    dir: str  # relative to the recording: pcaps/<group>/<point>

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "endpoint": self.endpoint.to_dict()}


def _rank(ep: Endpoint, devs: dict[str, Device]) -> tuple[int, str]:
    d = devs.get(ep.node_id)
    return (_ROLE_RANK.get(d.role if d else "host", 0), ep.interface)


def points(
    group: dict[str, Any],
    member_ids: list[str],
    links: list[dict[str, Any]],
    devs: dict[str, Device],
    *,
    folder: str,
) -> list[Point]:
    """Where the group captures (see the module doc). ``folder``: the group's
    folder name. Deduplicated by collision domain, in link order."""
    mine = set(member_ids)
    edge = group.get("listen") == "edge"
    wanted_links = set((group.get("members") or {}).get("links") or [])
    out: list[Point] = []
    seen: set[str] = set()
    for link in links:
        eps = [endpoint(link, ep) for ep in link.get("endpoints") or []]
        inside = [e for e in eps if e.node_id in mine]
        outside = [e for e in eps if e.node_id not in mine]
        explicit = link.get("connection_id") in wanted_links and link.get("connection_id")
        take = bool(inside) and (bool(outside) if edge else True)
        if not (take or explicit) or not eps:
            continue
        cd = link.get("collision_domain") or ""
        if cd in seen:
            continue
        seen.add(cd)
        if inside:
            ep = min(inside, key=lambda e: _rank(e, devs))
        else:  # a hand-picked link: its "from" end
            first = link.get("from")
            ep = sorted(eps, key=lambda e: e.node_id != first)[0]
        pid = f"{ep.machine}-{ep.interface}"
        out.append(Point(id=pid, group=folder, endpoint=ep, dir=f"pcaps/{folder}/{pid}"))
    return out


# ── the capture filter ──────────────────────────────────────────────────


def _cidrs(ips: set[str]) -> list[str]:
    """Addresses as few prefixes as cover exactly them."""
    nets: list[Any] = []
    for ip in ips:
        try:
            nets.append(ipaddress.ip_network(ip))
        except ValueError:
            continue
    v4 = [n for n in nets if n.version == 4]
    v6 = [n for n in nets if n.version == 6]
    out = [*ipaddress.collapse_addresses(v4), *ipaddress.collapse_addresses(v6)]
    return [str(n) for n in out]


def _term(prefix: str) -> str:
    net = ipaddress.ip_network(prefix)
    if net.num_addresses == 1:
        return f"host {net.network_address}"
    return f"net {net}"


def subnet_cidrs(data: dict[str, Any]) -> dict[str, str]:
    out = {}
    for _, sn in iter_subnets(data):
        cidr = str(sn.get("cidr") or "").strip()
        try:
            out[str(sn.get("id"))] = str(ipaddress.ip_network(cidr, strict=False))
        except ValueError:
            continue
    return out


def _ports(values: list[Any], group_name: str) -> list[str]:
    """``["502", "8000-8100"]`` → ``["port 502", "portrange 8000-8100"]``
    (either end: tcpdump's ``port``)."""
    out = []
    for raw in values:
        m = _PORT.match(str(raw).strip())
        if not m:
            raise GroupError(f"{group_name}: {raw!r} is not a port or range", "bad_port")
        lo, hi = int(m.group(1)), int(m.group(2) or m.group(1))
        if not (0 <= lo <= 65535 and 0 <= hi <= 65535) or lo > hi:
            raise GroupError(f"{group_name}: {raw!r} is not a port or range", "bad_port")
        out.append(f"port {lo}" if lo == hi else f"portrange {lo}-{hi}")
    return out


def compile_filter(
    flt: dict[str, Any],
    *,
    book: AddressBook,
    group_members: dict[str, list[str]],
    data: dict[str, Any],
    group_name: str = "A group",
) -> tuple[str, str | None]:
    """``(bpf, direction)``: the tcpdump filter and ``in``/``out``/None.
    ``protocols`` and ``ports`` form one list (``only``: any of them;
    ``except``: none of them; ``all``: ignored); peers and ``raw`` are ANDed."""
    parts: list[str] = []
    mode = flt.get("mode") or "all"
    if mode in ("only", "except"):
        # Protocols and ports are one list: keep (or drop) any of them.
        terms = [PROTOCOLS[k] for k in dict.fromkeys(flt.get("protocols") or []) if k in PROTOCOLS]
        terms += _ports(flt.get("ports") or [], group_name)
        if terms:
            joined = " or ".join(dict.fromkeys(terms))
            parts.append(joined if mode == "only" else f"not ({joined})")
    peers = flt.get("peers") or []
    if peers:
        ips: set[str] = set()
        nets: list[str] = []
        cidrs = subnet_cidrs(data)
        sites = {}
        for site, sn in iter_subnets(data):
            if str(sn.get("id")) in cidrs:
                sites.setdefault(str(site.get("id")), []).append(cidrs[str(sn.get("id"))])
        for p in peers:
            kind, pid = p.get("kind"), str(p.get("id") or "")
            if kind == "node":
                ips |= book.ips_of(pid)
            elif kind == "group":
                for n in group_members.get(pid, []):
                    ips |= book.ips_of(n)
            elif kind == "subnet" and pid in cidrs:
                nets.append(cidrs[pid])
            elif kind == "site":
                nets += sites.get(pid, [])
        terms = [*(_term(c) for c in _cidrs(ips)), *(f"net {n}" for n in dict.fromkeys(nets))]
        if not terms:
            raise GroupError(
                f"{group_name}: its filter's devices or subnets have no addresses",
                "empty_peers",
            )
        parts.append(" or ".join(terms))
    raw = str(flt.get("raw") or "").strip()
    if raw:
        parts.append(raw)
    if len(parts) == 1:
        bpf = parts[0]
    else:
        bpf = " and ".join(f"({p})" for p in parts)
    direction = flt.get("direction")
    return bpf, (direction if direction in ("in", "out") else None)


def tcpdump_argv(
    interface: str,
    out_dir: str,
    *,
    bpf: str,
    direction: str | None,
    snaplen: int,
    chunk_s: int,
    buffer_kib: int,
) -> list[str]:
    """tcpdump writing ``out_dir/<time>.pcap`` chunks itself, a new one every
    ``chunk_s`` seconds; buffered writes (no ``-U``), root kept (``-Z``) so it
    can write where the helper mounts the data volume."""
    argv = [
        "tcpdump",
        "-i",
        interface,
        "-n",
        "-Z",
        "root",
        "-B",
        str(max(int(buffer_kib), 64)),
        "-s",
        str(snaplen or 262144),
    ]
    if direction:
        argv += ["-Q", direction]
    argv += ["-G", str(max(int(chunk_s), 1)), "-w", f"{out_dir.rstrip('/')}/{CHUNK_PATTERN}"]
    if bpf:
        argv += ["--", bpf]
    return argv


# ── recipes written before groups ───────────────────────────────────────


def from_capture(capture: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A recipe's old ``capture`` list as groups: one per distinct filter
    (nodes and links as members, every device listening)."""
    groups: dict[tuple[str, bool], dict[str, Any]] = {}
    for c in capture or []:
        key = (str(c.get("filter") or "").strip(), bool(c.get("headers_only")))
        if key not in groups:
            n = len(groups)
            groups[key] = {
                "id": f"capture-{n + 1}" if n else "capture",
                "name": "Capture points" + (f" {n + 1}" if n else ""),
                "members": {"nodes": [], "links": []},
                "listen": "devices",
                "filter": {"mode": "all", "raw": key[0]},
                "display_filter": "",
                "headers_only": key[1],
            }
        g = groups[key]
        target = c.get("target") or {}
        if target.get("kind") == "link" and target.get("connection_id"):
            g["members"]["links"].append(str(target["connection_id"]))
        elif target.get("node_id"):
            g["members"]["nodes"].append(str(target["node_id"]))
    return list(groups.values())
