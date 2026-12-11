"""Feature sets computed from packets (pure): per time window, per node.

A feature set is a small plugin: it documents its columns (``ColumnDoc``,
which the bundle's README lists), consumes every packet of a capture point
with the label of the flow it belongs to, and yields rows. Builds run the
enabled ones in one pass over each pcap. Two ship with v1:

- ``windows``: per capture point and time window, packet/byte counts, the
  protocol mix, header-field statistics, distinct addresses and ports, new
  connections, well-known application ports, and the window's label.
- ``counts``: per capture point, window and node, what the node sent and
  received: packets, bytes, connections, distinct peers, port fan-out, SYNs,
  resets and unreachables (the shape of scans and floods), and its label.

Windows are aligned on the recording's start (``t0``): window ``i`` covers
``[t0 + i·w, t0 + (i+1)·w)``. ``windows`` has a row for every window of the
recording, empty ones included; ``counts`` only rows where the node had
packets.

Builds stream: packets arrive in time order per capture point, so once a
stretch of a point's packets is read, ``flush(upto)`` yields the rows of every
window before ``upto`` and forgets them (``rows()`` flushes everything). A
window set given ``idle_s`` also forgets connections not seen for that long
(``new_conns`` counts a connection again after such a silence, as a flow
meter would start a new flow).
"""

from __future__ import annotations

import bisect
import math
import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from domain.datasets.addressing import AddressBook
from domain.datasets.labels import window_label
from domain.datasets.packets import ACK, FIN, ICMP, ICMP6, PSH, RST, SYN, TCP, UDP, Hdr

# Well-known ports counted per window, by name (ICS first).
APP_PORTS: dict[int, str] = {
    502: "modbus",
    2404: "iec104",
    20000: "dnp3",
    102: "s7",
    44818: "enip",
    47808: "bacnet",
    1883: "mqtt",
    22: "ssh",
    23: "telnet",
    53: "dns",
    80: "http",
    8080: "http",
    443: "https",
    161: "snmp",
    5201: "iperf3",
}
APP_NAMES: list[str] = list(dict.fromkeys(APP_PORTS.values()))


@dataclass(frozen=True)
class ColumnDoc:
    name: str
    type: str  # int | float | str
    doc: str


def flow_key(proto: int | None, a: str | None, pa: int, b: str | None, pb: int) -> tuple:
    """A connection's direction-free key (both ends sorted)."""
    x, y = (a or "", pa or 0), (b or "", pb or 0)
    return (proto or 0, *(x + y if x <= y else y + x))


class FlowLabels:
    """Each packet's flow label, by connection key and time (built from a
    capture point's labelled flows)."""

    def __init__(self, tolerance_s: float = 0.002) -> None:
        self.tol = tolerance_s
        self._by_key: dict[tuple, list[tuple[float, float, str, str]]] = {}
        self._sorted = True

    def add(self, key: tuple, first: float, last: float, label: str) -> None:
        self._by_key.setdefault(key, []).append((first, last, label))
        self._sorted = False

    def lookup(self, key: tuple, ts: float) -> str | None:
        if not self._sorted:
            for spans in self._by_key.values():
                spans.sort()
            self._sorted = True
        spans = self._by_key.get(key)
        if not spans:
            return None
        i = bisect.bisect_right(spans, (ts + self.tol, math.inf)) - 1
        while i >= 0:
            first, last, label = spans[i]
            if first - self.tol <= ts <= last + self.tol:
                return label
            if last + self.tol < ts - 3600:  # far behind; stop scanning
                break
            i -= 1
        return None


class FeatureSet(Protocol):
    name: str
    title: str

    def columns(self) -> list[ColumnDoc]: ...

    def consume(self, point: str, h: Hdr, label: str | None) -> None: ...

    def index(self, ts: float) -> int: ...

    def flush(self, upto: int | None = None) -> Iterator[dict[str, Any]]: ...

    def rows(self) -> Iterator[dict[str, Any]]: ...


def _std(n: int, s: float, s2: float) -> float:
    return math.sqrt(max(s2 / n - (s / n) ** 2, 0.0)) if n > 1 else 0.0


def _r(x: float, digits: int = 3) -> float:
    return round(x, digits)


def column_slug(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_") or "label"


class LabelColumns:
    """A labelled table's label columns: the row's ``label``, every label in
    it, and its IP packets per label (``pkts_<label>``, the default too)."""

    def __init__(self, order: list[str], default: str) -> None:
        self.order = list(order)
        self.default = default
        names = [*(x for x in self.order if x != default), default]
        self.pkts: dict[str, str] = {}
        used: set[str] = {"pkts"}
        for name in names:
            col = f"pkts_{column_slug(name)}"
            n = 2
            while col in used:
                col, n = f"pkts_{column_slug(name)}_{n}", n + 1
            used.add(col)
            self.pkts[name] = col

    def columns(self) -> list[ColumnDoc]:
        return [
            ColumnDoc(
                "label",
                "str",
                "The row's label: the highest-priority label among its "
                f"packets, else {self.default!r}",
            ),
            ColumnDoc("labels", "str", "Every label among the row's packets, ';'-separated"),
            *(
                ColumnDoc(col, "int", f"IP packets labelled {name!r}")
                for name, col in self.pkts.items()
            ),
        ]

    def values(self, by_label: dict[str, int]) -> dict[str, Any]:
        present = sorted(
            (n for n, k in by_label.items() if k),
            key=lambda n: (self.order.index(n) if n in self.order else len(self.order), n),
        )
        return {
            "label": window_label(by_label, self.order, self.default),
            "labels": ";".join(present),
            **{col: by_label.get(name, 0) for name, col in self.pkts.items()},
        }


TIME_COLUMNS = [
    ColumnDoc("capture_point", "str", "The capture point (see manifest.json points)"),
    ColumnDoc("window", "int", "Window index from the recording's start"),
    ColumnDoc("t_start", "float", "Window start, epoch seconds"),
    ColumnDoc("t_rel_s", "float", "Window start, seconds since the recording started"),
]


@dataclass
class _Win:
    packets: int = 0
    bytes: int = 0
    ip: int = 0
    non_ip: int = 0
    arp: int = 0
    tcp: int = 0
    udp: int = 0
    icmp: int = 0
    other_ip: int = 0
    len_sum: float = 0.0
    len_sq: float = 0.0
    len_min: int | None = None
    len_max: int = 0
    last_ts: float | None = None
    iat_n: int = 0
    iat_sum: float = 0.0
    iat_sq: float = 0.0
    ttl_sum: float = 0.0
    ttl_n: int = 0
    syn: int = 0
    synack: int = 0
    fin: int = 0
    rst: int = 0
    psh: int = 0
    srcs: set = field(default_factory=set)
    dsts: set = field(default_factory=set)
    dports: set = field(default_factory=set)
    pairs: set = field(default_factory=set)
    new_conns: int = 0
    apps: dict = field(default_factory=dict)
    by_label: dict = field(default_factory=dict)


class _Windowed:
    """Window bookkeeping shared by the feature sets."""

    def __init__(
        self, t0: float, window_s: float, t_end: float | None, labels: LabelColumns | None
    ) -> None:
        self.t0 = t0
        self.w = window_s
        self.t_end = t_end
        self.labels = labels

    def index(self, ts: float) -> int:
        return max(0, int((ts - self.t0) // self.w))

    def times(self, i: int) -> dict[str, Any]:
        start = self.t0 + i * self.w
        return {"window": i, "t_start": _r(start, 6), "t_rel_s": _r(i * self.w, 6)}

    def last_index(self) -> int | None:
        if self.t_end is None:
            return None
        return max(0, math.ceil((self.t_end - self.t0) / self.w) - 1)

    def label_cols(self, by_label: dict[str, int]) -> dict[str, Any]:
        return self.labels.values(by_label) if self.labels else {}

    def label_docs(self) -> list[ColumnDoc]:
        return self.labels.columns() if self.labels else []

    def count_label(self, by_label: dict[str, int], label: str | None) -> None:
        if self.labels is not None:
            lab = label or self.labels.default
            by_label[lab] = by_label.get(lab, 0) + 1


class WindowFeatures(_Windowed):
    name = "windows"
    title = "Window features"

    def __init__(
        self,
        t0: float,
        window_s: float,
        *,
        t_end: float | None = None,
        labels: LabelColumns | None = None,
        idle_s: float | None = None,
    ) -> None:
        super().__init__(t0, window_s, t_end, labels)
        self._wins: dict[tuple[str, int], _Win] = {}
        self._points: list[str] = []
        self._seen: dict[str, dict[tuple, float]] = {}  # connection -> last packet
        self._next: dict[str, int] = {}  # the next window a point emits
        self.idle_s = idle_s

    def columns(self) -> list[ColumnDoc]:
        cols = [
            *TIME_COLUMNS,
            ColumnDoc("window_s", "float", "Window length, seconds"),
            ColumnDoc("packets", "int", "Packets"),
            ColumnDoc("bytes", "int", "Bytes on the wire"),
            ColumnDoc("pps", "float", "Packets per second"),
            ColumnDoc("bps", "float", "Bits per second"),
            ColumnDoc("ip_packets", "int", "IPv4/IPv6 packets"),
            ColumnDoc("non_ip_packets", "int", "Packets that are not IP (ARP, LLDP, STP…)"),
            ColumnDoc("arp_packets", "int", "ARP packets"),
            ColumnDoc("tcp_packets", "int", "TCP packets"),
            ColumnDoc("udp_packets", "int", "UDP packets"),
            ColumnDoc("icmp_packets", "int", "ICMP and ICMPv6 packets"),
            ColumnDoc("other_ip_packets", "int", "Other IP protocols (OSPF, IGMP…)"),
            ColumnDoc("tcp_ratio", "float", "TCP share of IP packets"),
            ColumnDoc("udp_ratio", "float", "UDP share of IP packets"),
            ColumnDoc("icmp_ratio", "float", "ICMP share of IP packets"),
            ColumnDoc("len_mean", "float", "Packet length mean, bytes"),
            ColumnDoc("len_std", "float", "Packet length standard deviation"),
            ColumnDoc("len_min", "int", "Smallest packet, bytes"),
            ColumnDoc("len_max", "int", "Largest packet, bytes"),
            ColumnDoc("iat_mean_ms", "float", "Mean time between packets, ms"),
            ColumnDoc("iat_std_ms", "float", "Standard deviation of the time between packets"),
            ColumnDoc("ttl_mean", "float", "Mean IP TTL / hop limit"),
            ColumnDoc("tcp_syn", "int", "TCP SYN without ACK (connection attempts)"),
            ColumnDoc("tcp_synack", "int", "TCP SYN+ACK"),
            ColumnDoc("tcp_fin", "int", "TCP FIN"),
            ColumnDoc("tcp_rst", "int", "TCP RST"),
            ColumnDoc("tcp_psh", "int", "TCP PSH"),
            ColumnDoc("uniq_src_ips", "int", "Distinct source addresses"),
            ColumnDoc("uniq_dst_ips", "int", "Distinct destination addresses"),
            ColumnDoc("uniq_dst_ports", "int", "Distinct TCP/UDP destination ports"),
            ColumnDoc("uniq_pairs", "int", "Distinct (source, destination) address pairs"),
            ColumnDoc("new_conns", "int", "Connections first seen in this window"),
        ]
        cols += [
            ColumnDoc(f"app_{n}", "int", f"Packets to or from the {n} port(s)") for n in APP_NAMES
        ]
        return cols + self.label_docs()

    def consume(self, point: str, h: Hdr, label: str | None) -> None:
        if point not in self._seen:
            self._points.append(point)
            self._seen[point] = {}
            self._next[point] = 0
        w = self._wins.get((point, i := self.index(h.ts)))
        if w is None:
            w = self._wins[(point, i)] = _Win()
        w.packets += 1
        w.bytes += h.length
        w.len_sum += h.length
        w.len_sq += h.length * h.length
        w.len_min = h.length if w.len_min is None else min(w.len_min, h.length)
        w.len_max = max(w.len_max, h.length)
        if w.last_ts is not None:
            gap = h.ts - w.last_ts
            w.iat_n += 1
            w.iat_sum += gap
            w.iat_sq += gap * gap
        w.last_ts = h.ts
        if not h.ip:
            w.non_ip += 1
            if h.arp:
                w.arp += 1
            return
        w.ip += 1
        if h.proto == TCP:
            w.tcp += 1
            f = h.flags
            if f & SYN and not f & ACK:
                w.syn += 1
            elif f & SYN:
                w.synack += 1
            w.fin += bool(f & FIN)
            w.rst += bool(f & RST)
            w.psh += bool(f & PSH)
        elif h.proto == UDP:
            w.udp += 1
        elif h.proto in (ICMP, ICMP6):
            w.icmp += 1
        else:
            w.other_ip += 1
        if h.ttl is not None:
            w.ttl_sum += h.ttl
            w.ttl_n += 1
        w.srcs.add(h.src)
        w.dsts.add(h.dst)
        w.pairs.add((h.src, h.dst))
        if h.proto in (TCP, UDP):
            w.dports.add(h.dport)
            app = APP_PORTS.get(h.dport) or APP_PORTS.get(h.sport)
            if app:
                w.apps[app] = w.apps.get(app, 0) + 1
        key = flow_key(h.proto, h.src, h.sport, h.dst, h.dport)
        seen = self._seen[point]
        last = seen.get(key)
        if last is None or (self.idle_s is not None and h.ts - last > self.idle_s):
            w.new_conns += 1
        seen[key] = h.ts
        self.count_label(w.by_label, label)

    def flush(self, upto: int | None = None) -> Iterator[dict[str, Any]]:
        """Rows of every window before ``upto`` (None: all, through the
        recording's end), empty ones included, each once; then forgotten."""
        last = self.last_index()
        for point in self._points:
            start = self._next[point]
            if upto is None:
                idx = [i for (p, i) in self._wins if p == point]
                stop = max(idx + ([last] if last is not None else []) + [start - 1]) + 1
            else:
                stop = upto
            for i in range(start, stop):
                yield self._row(point, i, self._wins.pop((point, i), None) or _Win())
            self._next[point] = max(start, stop)
            if self.idle_s is not None and upto is not None:
                cutoff = self.t0 + upto * self.w - self.idle_s
                seen = self._seen[point]
                for key in [k for k, t in seen.items() if t < cutoff]:
                    del seen[key]

    def rows(self) -> Iterator[dict[str, Any]]:
        return self.flush(None)

    def _row(self, point: str, i: int, w: _Win) -> dict[str, Any]:
        n, ip = w.packets, max(w.ip, 1)
        row: dict[str, Any] = {
            "capture_point": point,
            **self.times(i),
            "window_s": self.w,
            "packets": n,
            "bytes": w.bytes,
            "pps": _r(n / self.w),
            "bps": _r(w.bytes * 8 / self.w),
            "ip_packets": w.ip,
            "non_ip_packets": w.non_ip,
            "arp_packets": w.arp,
            "tcp_packets": w.tcp,
            "udp_packets": w.udp,
            "icmp_packets": w.icmp,
            "other_ip_packets": w.other_ip,
            "tcp_ratio": _r(w.tcp / ip) if w.ip else 0.0,
            "udp_ratio": _r(w.udp / ip) if w.ip else 0.0,
            "icmp_ratio": _r(w.icmp / ip) if w.ip else 0.0,
            "len_mean": _r(w.len_sum / n) if n else 0.0,
            "len_std": _r(_std(n, w.len_sum, w.len_sq)),
            "len_min": w.len_min or 0,
            "len_max": w.len_max,
            "iat_mean_ms": _r(1000 * w.iat_sum / w.iat_n) if w.iat_n else 0.0,
            "iat_std_ms": _r(1000 * _std(w.iat_n, w.iat_sum, w.iat_sq)),
            "ttl_mean": _r(w.ttl_sum / w.ttl_n) if w.ttl_n else 0.0,
            "tcp_syn": w.syn,
            "tcp_synack": w.synack,
            "tcp_fin": w.fin,
            "tcp_rst": w.rst,
            "tcp_psh": w.psh,
            "uniq_src_ips": len(w.srcs),
            "uniq_dst_ips": len(w.dsts),
            "uniq_dst_ports": len(w.dports),
            "uniq_pairs": len(w.pairs),
            "new_conns": w.new_conns,
        }
        for name in APP_NAMES:
            row[f"app_{name}"] = w.apps.get(name, 0)
        row.update(self.label_cols(w.by_label))
        return row


@dataclass
class _Node:
    pkts_out: int = 0
    pkts_in: int = 0
    bytes_out: int = 0
    bytes_in: int = 0
    syn_out: int = 0
    syn_in: int = 0
    rst_in: int = 0
    rst_out: int = 0
    unreach_in: int = 0
    peers_out: set = field(default_factory=set)
    peers_in: set = field(default_factory=set)
    ports_out: set = field(default_factory=set)
    targets_out: set = field(default_factory=set)
    conns_out: set = field(default_factory=set)
    conns_in: set = field(default_factory=set)
    by_label: dict = field(default_factory=dict)


class CountFeatures(_Windowed):
    name = "counts"
    title = "Count features"

    def __init__(
        self,
        t0: float,
        window_s: float,
        book: AddressBook,
        *,
        t_end: float | None = None,
        labels: LabelColumns | None = None,
    ) -> None:
        super().__init__(t0, window_s, t_end, labels)
        self.book = book
        self._cells: dict[tuple[str, int, str], _Node] = {}

    def columns(self) -> list[ColumnDoc]:
        cols = [
            *TIME_COLUMNS,
            ColumnDoc("node", "str", "The node (AE3GIS device id)"),
            ColumnDoc("node_name", "str", "The node's name in the topology"),
            ColumnDoc("pkts_out", "int", "IP packets the node sent"),
            ColumnDoc("pkts_in", "int", "IP packets the node received"),
            ColumnDoc("bytes_out", "int", "Bytes the node sent"),
            ColumnDoc("bytes_in", "int", "Bytes the node received"),
            ColumnDoc("conns_out", "int", "Connections the node opened (TCP SYN, new UDP/other)"),
            ColumnDoc("conns_in", "int", "Connections opened to the node"),
            ColumnDoc("peers_out", "int", "Distinct addresses the node sent to"),
            ColumnDoc("peers_in", "int", "Distinct addresses that sent to the node"),
            ColumnDoc("dst_ports_out", "int", "Distinct destination ports the node used (fan-out)"),
            ColumnDoc("targets_out", "int", "Distinct (address, port) the node sent to"),
            ColumnDoc("syn_out", "int", "TCP SYN (no ACK) the node sent"),
            ColumnDoc("syn_in", "int", "TCP SYN (no ACK) the node received"),
            ColumnDoc("rst_out", "int", "TCP RST the node sent"),
            ColumnDoc("rst_in", "int", "TCP RST the node received"),
            ColumnDoc("unreach_in", "int", "ICMP destination-unreachable the node received"),
        ]
        return cols + self.label_docs()

    def _cell(self, point: str, i: int, node: str) -> _Node:
        c = self._cells.get((point, i, node))
        if c is None:
            c = self._cells[(point, i, node)] = _Node()
        return c

    def consume(self, point: str, h: Hdr, label: str | None) -> None:
        if not h.ip:
            return
        i = self.index(h.ts)
        key = flow_key(h.proto, h.src, h.sport, h.dst, h.dport)
        opening = (h.proto == TCP and h.flags & SYN and not h.flags & ACK) or h.proto != TCP
        for node, out in ((self.book.node_of(h.src), True), (self.book.node_of(h.dst), False)):
            if node is None:
                continue
            c = self._cell(point, i, node)
            if out:
                c.pkts_out += 1
                c.bytes_out += h.length
                c.peers_out.add(h.dst)
                if h.proto in (TCP, UDP):
                    c.ports_out.add(h.dport)
                    c.targets_out.add((h.dst, h.dport))
                if opening:
                    c.conns_out.add(key)
                if h.proto == TCP:
                    c.syn_out += bool(h.flags & SYN and not h.flags & ACK)
                    c.rst_out += bool(h.flags & RST)
            else:
                c.pkts_in += 1
                c.bytes_in += h.length
                c.peers_in.add(h.src)
                if opening:
                    c.conns_in.add(key)
                if h.proto == TCP:
                    c.syn_in += bool(h.flags & SYN and not h.flags & ACK)
                    c.rst_in += bool(h.flags & RST)
                if h.icmp_type in ((3,) if h.proto == ICMP else (1,) if h.proto == ICMP6 else ()):
                    c.unreach_in += 1
            self.count_label(c.by_label, label)

    def flush(self, upto: int | None = None) -> Iterator[dict[str, Any]]:
        """Rows of the cells of every window before ``upto`` (None: all),
        then forgotten."""
        keys = sorted(k for k in self._cells if upto is None or k[1] < upto)
        for point, i, node in keys:
            c = self._cells.pop((point, i, node))
            yield {
                "capture_point": point,
                **self.times(i),
                "node": node,
                "node_name": self.book.name_of(node),
                "pkts_out": c.pkts_out,
                "pkts_in": c.pkts_in,
                "bytes_out": c.bytes_out,
                "bytes_in": c.bytes_in,
                "conns_out": len(c.conns_out),
                "conns_in": len(c.conns_in),
                "peers_out": len(c.peers_out),
                "peers_in": len(c.peers_in),
                "dst_ports_out": len(c.ports_out),
                "targets_out": len(c.targets_out),
                "syn_out": c.syn_out,
                "syn_in": c.syn_in,
                "rst_out": c.rst_out,
                "rst_in": c.rst_in,
                "unreach_in": c.unreach_in,
                **self.label_cols(c.by_label),
            }

    def rows(self) -> Iterator[dict[str, Any]]:
        return self.flush(None)


def label_counts(
    labels: Iterable[str] | Mapping[str, int], order: list[str], default: str
) -> dict[str, int]:
    """How many rows per label (each row's label, or label → rows), in
    priority order (the default last)."""
    seen: dict[str, int] = {}
    if isinstance(labels, Mapping):
        seen = {str(k): int(v) for k, v in labels.items()}
    else:
        for lab in labels:
            seen[lab] = seen.get(lab, 0) + 1
    names = [
        *(x for x in order if x != default),
        default,
        *sorted(set(seen) - set(order) - {default}),
    ]
    return {name: seen.get(name, 0) for name in names}
