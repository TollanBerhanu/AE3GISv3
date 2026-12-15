"""Crafted packets for dataset tests: Ethernet frames carrying IPv4 TCP, UDP,
ICMP and ARP, with the timestamps a test chooses, written as a pcap file."""

from __future__ import annotations

import ipaddress
import struct
from pathlib import Path

from domain.pcap import global_header, record

SYN, ACK, FIN, RST, PSH = 0x02, 0x10, 0x01, 0x04, 0x08
MAC_A, MAC_B = b"\x02\x42\x0a\x00\x00\x01", b"\x02\x42\x0a\x00\x00\x02"


def _ip(src: str, dst: str, proto: int, payload: bytes, ttl: int = 64) -> bytes:
    header = struct.pack(
        "!BBHHHBBH4s4s",
        0x45,
        0,
        20 + len(payload),
        1,
        0x4000,
        ttl,
        proto,
        0,
        ipaddress.IPv4Address(src).packed,
        ipaddress.IPv4Address(dst).packed,
    )
    return header + payload


def ether(payload: bytes, ethertype: int = 0x0800) -> bytes:
    return MAC_B + MAC_A + struct.pack("!H", ethertype) + payload


def tcp(src: str, sport: int, dst: str, dport: int, flags: int = ACK, data: bytes = b"") -> bytes:
    seg = struct.pack("!HHIIHHHH", sport, dport, 1, 1, (5 << 12) | flags, 65535, 0, 0) + data
    return ether(_ip(src, dst, 6, seg))


def udp(src: str, sport: int, dst: str, dport: int, data: bytes = b"x" * 32) -> bytes:
    seg = struct.pack("!HHHH", sport, dport, 8 + len(data), 0) + data
    return ether(_ip(src, dst, 17, seg))


def icmp(src: str, dst: str, typ: int = 8) -> bytes:
    return ether(_ip(src, dst, 1, struct.pack("!BBHHH", typ, 0, 0, 1, 1) + b"p" * 16))


def arp(sender: str, target: str) -> bytes:
    body = struct.pack("!HHBBH", 1, 0x0800, 6, 4, 1) + MAC_A
    body += ipaddress.IPv4Address(sender).packed + b"\x00" * 6
    body += ipaddress.IPv4Address(target).packed
    return ether(body, 0x0806)


def tcp_session(
    t: float, client: str, cport: int, server: str, sport: int, *, data: int = 3, gap: float = 0.01
) -> list[tuple[float, bytes]]:
    """A whole TCP connection: handshake, ``data`` request/response pairs, close."""
    out = [
        (t, tcp(client, cport, server, sport, SYN)),
        (t + gap, tcp(server, sport, client, cport, SYN | ACK)),
        (t + 2 * gap, tcp(client, cport, server, sport, ACK)),
    ]
    at = t + 3 * gap
    for _ in range(data):
        out.append((at, tcp(client, cport, server, sport, PSH | ACK, b"q" * 12)))
        out.append((at + gap, tcp(server, sport, client, cport, PSH | ACK, b"r" * 40)))
        at += 2 * gap
    out += [
        (at, tcp(client, cport, server, sport, FIN | ACK)),
        (at + gap, tcp(server, sport, client, cport, FIN | ACK)),
        (at + 2 * gap, tcp(client, cport, server, sport, ACK)),
    ]
    return out


def write_pcap(path: Path, packets: list[tuple[float, bytes]]) -> Path:
    with path.open("wb") as fh:
        fh.write(global_header())
        for ts, frame in sorted(packets, key=lambda p: p[0]):
            fh.write(record(ts, frame))
    return path
