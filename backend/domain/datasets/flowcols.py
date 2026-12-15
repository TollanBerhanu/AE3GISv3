"""What each flow column means (pure): NFStream's, then AE3GIS's.

NFStream (pinned in requirements.txt) names its post-mortem statistics
systematically (``<direction>_<stat>_<metric>``), so their docs are built from
the name; the identity columns are written out. A column NFStream adds later
still gets a generic line, so the README never omits a column.
"""

from __future__ import annotations

import re

from domain.datasets.features import ColumnDoc

_DIRECTIONS = {
    "bidirectional": "both directions",
    "src2dst": "source → destination",
    "dst2src": "destination → source",
}
_STATS = {"min": "Minimum", "mean": "Mean", "stddev": "Standard deviation of", "max": "Maximum"}
_METRICS = {"ps": "packet size (bytes)", "piat_ms": "packet inter-arrival time (ms)"}

_FIXED = {
    "id": ("int", "Flow number within its capture point (NFStream)"),
    "expiration_id": (
        "int",
        "Why NFStream ended the flow: 0 idle timeout, 1 active timeout, -1 end",
    ),
    "src_ip": ("str", "Source address: the end that sent the first packet seen"),
    "src_mac": ("str", "Source MAC address"),
    "src_oui": ("str", "Source MAC vendor prefix"),
    "src_port": ("int", "Source port (0 for protocols without ports)"),
    "dst_ip": ("str", "Destination address"),
    "dst_mac": ("str", "Destination MAC address"),
    "dst_oui": ("str", "Destination MAC vendor prefix"),
    "dst_port": ("int", "Destination port (0 for protocols without ports)"),
    "protocol": ("int", "IP protocol number (6 TCP, 17 UDP, 1 ICMP…)"),
    "ip_version": ("int", "4 or 6"),
    "vlan_id": ("int", "802.1Q VLAN id (0 when untagged)"),
    "tunnel_id": ("int", "Tunnel id (0 when none)"),
    "application_name": ("str", "Application protocol detected by nDPI"),
    "application_category_name": ("str", "nDPI's category for the application"),
    "application_is_guessed": ("int", "1 when nDPI guessed the application from ports only"),
    "application_confidence": ("int", "nDPI's detection confidence"),
    "requested_server_name": ("str", "Server name requested (TLS SNI, HTTP Host, DNS query)"),
    "client_fingerprint": ("str", "Client fingerprint (e.g. JA4) when nDPI computes one"),
    "server_fingerprint": ("str", "Server fingerprint when nDPI computes one"),
    "user_agent": ("str", "HTTP user agent"),
    "content_type": ("str", "HTTP content type"),
}

_PATTERNS: list[tuple[re.Pattern[str], str, str]] = [
    (re.compile(r"^(\w+?)_first_seen_ms$"), "int", "First packet ({d}), epoch milliseconds"),
    (re.compile(r"^(\w+?)_last_seen_ms$"), "int", "Last packet ({d}), epoch milliseconds"),
    (re.compile(r"^(\w+?)_duration_ms$"), "int", "Duration ({d}), milliseconds"),
    (re.compile(r"^(\w+?)_packets$"), "int", "Packets ({d})"),
    (re.compile(r"^(\w+?)_bytes$"), "int", "Bytes ({d})"),
]
_STAT = re.compile(r"^(bidirectional|src2dst|dst2src)_(min|mean|stddev|max)_(ps|piat_ms)$")
_FLAG = re.compile(r"^(bidirectional|src2dst|dst2src)_(\w+)_packets$")
_SPLT = re.compile(r"^splt_(direction|ps|piat_ms)$")
_SPLT_DOCS = {
    "direction": "Direction of each of the first packets (0 src→dst, 1 dst→src, -1 none)",
    "ps": "Size of each of the first packets (bytes; -1 none)",
    "piat_ms": "Inter-arrival time of each of the first packets (ms; -1 none)",
}
_FLAGS = {"syn", "cwr", "ece", "urg", "ack", "psh", "rst", "fin"}

AE3GIS_FLOW_COLUMNS = [
    ColumnDoc("capture_point", "str", "The capture point that saw the flow"),
    ColumnDoc("src_node", "str", "Node owning src_ip (AE3GIS device id; empty if unknown)"),
    ColumnDoc("dst_node", "str", "Node owning dst_ip"),
    ColumnDoc("src_name", "str", "src_node's name in the topology"),
    ColumnDoc("dst_name", "str", "dst_node's name in the topology"),
    ColumnDoc("t_start_s", "float", "First packet, seconds since the recording started"),
    ColumnDoc("t_end_s", "float", "Last packet, seconds since the recording started"),
]
FLOW_LABEL_COLUMNS = [
    ColumnDoc("label", "str", "attack, benign, unlabeled or ambiguous (see Labels)"),
    ColumnDoc("label_class", "str", "The class of the activity (or rule); 'mixed' when several"),
    ColumnDoc("label_tier", "str", "How the label was found: exact, declared, node, rule, none"),
    ColumnDoc("label_blocks", "str", "Recipe blocks the label came from, ';'-separated"),
    ColumnDoc("label_rule", "str", "The rule that labelled the flow, if one did"),
]


def nfstream_doc(name: str) -> ColumnDoc:
    if name in _FIXED:
        typ, doc = _FIXED[name]
        return ColumnDoc(name, typ, doc)
    if m := _STAT.match(name):
        d, stat, metric = m.groups()
        return ColumnDoc(name, "float", f"{_STATS[stat]} {_METRICS[metric]}, {_DIRECTIONS[d]}")
    if (m := _FLAG.match(name)) and m.group(2) in _FLAGS:
        d, flag = m.groups()
        return ColumnDoc(name, "int", f"Packets with the TCP {flag.upper()} flag, {_DIRECTIONS[d]}")
    if m := _SPLT.match(name):
        return ColumnDoc(name, "str", _SPLT_DOCS[m.group(1)])
    for rx, typ, doc in _PATTERNS:
        if (m := rx.match(name)) and m.group(1) in _DIRECTIONS:
            return ColumnDoc(name, typ, doc.format(d=_DIRECTIONS[m.group(1)]))
    return ColumnDoc(name, "str", "NFStream column")


def flow_columns(nfstream_names: list[str], *, labeled: bool) -> list[ColumnDoc]:
    cols = [*AE3GIS_FLOW_COLUMNS, *(nfstream_doc(n) for n in nfstream_names)]
    return cols + (FLOW_LABEL_COLUMNS if labeled else [])
