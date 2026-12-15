"""Packet headers for features (pure; never raises on a bad packet).

The fields window and count features need, from a pcap record: addresses,
IP protocol, ports, TCP flags, TTL. Lean on purpose (a build reads every
packet of every capture point): ``domain/packets.py`` makes the live view's
one-line summaries, this makes tuples. Ethernet (with 802.1Q/QinQ tags) and
Linux cooked captures (SLL, SLL2) are understood.
"""

from __future__ import annotations

import socket
import struct
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from domain.pcap import (
    LINKTYPE_ETHERNET,
    LINKTYPE_LINUX_SLL,
    LINKTYPE_LINUX_SLL2,
    PcapError,
    PcapSplitter,
)

ETH_IPV4, ETH_IPV6, ETH_ARP = 0x0800, 0x86DD, 0x0806
TCP, UDP, ICMP, ICMP6 = 6, 17, 1, 58
SYN, ACK, FIN, RST, PSH = 0x02, 0x10, 0x01, 0x04, 0x08


@dataclass(slots=True)
class Hdr:
    ts: float
    length: int  # on the wire (the record's original length)
    ethertype: int = 0
    src: str | None = None  # IP (or ARP sender/target) addresses
    dst: str | None = None
    proto: int | None = None  # IP protocol number
    sport: int = 0
    dport: int = 0
    flags: int = 0  # TCP flags
    ttl: int | None = None
    icmp_type: int | None = None

    @property
    def ip(self) -> bool:
        return self.ethertype in (ETH_IPV4, ETH_IPV6) and self.src is not None

    @property
    def arp(self) -> bool:
        return self.ethertype == ETH_ARP


def _l4(h: Hdr, proto: int, seg: bytes | memoryview) -> None:
    h.proto = proto
    if proto in (TCP, UDP) and len(seg) >= 4:
        h.sport, h.dport = struct.unpack_from("!HH", seg)
        if proto == TCP and len(seg) >= 14:
            h.flags = seg[13] & 0x3F
    elif proto in (ICMP, ICMP6) and len(seg) >= 1:
        h.icmp_type = seg[0]


def _ipv4(h: Hdr, pkt: memoryview) -> None:
    if len(pkt) < 20:
        return
    ihl = (pkt[0] & 0x0F) * 4
    h.ttl = pkt[8]
    h.src = socket.inet_ntop(socket.AF_INET, bytes(pkt[12:16]))
    h.dst = socket.inet_ntop(socket.AF_INET, bytes(pkt[16:20]))
    frag = struct.unpack_from("!H", pkt, 6)[0] & 0x1FFF
    if frag:  # a later fragment carries no L4 header
        h.proto = pkt[9]
        return
    _l4(h, pkt[9], pkt[ihl:])


def _ipv6(h: Hdr, pkt: memoryview) -> None:
    if len(pkt) < 40:
        return
    h.ttl = pkt[7]
    h.src = socket.inet_ntop(socket.AF_INET6, bytes(pkt[8:24]))
    h.dst = socket.inet_ntop(socket.AF_INET6, bytes(pkt[24:40]))
    nh, seg = pkt[6], pkt[40:]
    while nh in (0, 43, 60) and len(seg) >= 8:  # hop-by-hop, routing, dest options
        nh, seg = seg[0], seg[(seg[1] + 1) * 8 :]
    _l4(h, nh, seg)


def _arp(h: Hdr, pkt: memoryview) -> None:
    if len(pkt) >= 28:
        h.src = socket.inet_ntop(socket.AF_INET, bytes(pkt[14:18]))
        h.dst = socket.inet_ntop(socket.AF_INET, bytes(pkt[24:28]))


def parse(data: bytes, ts: float, origlen: int, linktype: int | None) -> Hdr:
    h = Hdr(ts=ts, length=origlen)
    view = memoryview(data)
    try:
        if linktype == LINKTYPE_ETHERNET:
            (etype,) = struct.unpack_from("!H", view, 12)
            off = 14
            while etype in (0x8100, 0x88A8):
                (etype,) = struct.unpack_from("!H", view, off + 2)
                off += 4
        elif linktype == LINKTYPE_LINUX_SLL:
            (etype,) = struct.unpack_from("!H", view, 14)
            off = 16
        elif linktype == LINKTYPE_LINUX_SLL2:
            (etype,) = struct.unpack_from("!H", view, 0)
            off = 20
        else:
            return h
        h.ethertype = etype
        payload = view[off:]
        if etype == ETH_IPV4:
            _ipv4(h, payload)
        elif etype == ETH_IPV6:
            _ipv6(h, payload)
        elif etype == ETH_ARP:
            _arp(h, payload)
    except (struct.error, IndexError, ValueError):
        pass
    return h


def read_pcap(path: Path, chunk: int = 1 << 20) -> Iterator[Hdr]:
    """Every packet of a classic pcap file, parsed. A truncated last record
    (a capture cut mid-write) is ignored; a corrupt stream raises PcapError."""
    splitter = PcapSplitter()
    with path.open("rb") as fh:
        while block := fh.read(chunk):
            for rec in splitter.feed(block):
                yield parse(rec.data, rec.ts, rec.origlen, splitter.linktype)
    if splitter.header is None and path.stat().st_size:
        raise PcapError(f"{path.name} is not a pcap file")
