"""The frames a capture sees in a simulated lab: pings and web requests, as bytes."""

from __future__ import annotations

import itertools
import re
import struct
from collections.abc import Callable
from ipaddress import IPv4Address

from engine import fake_tools

MSS = 1448
SYN, ACK, PSH_ACK, FIN_ACK, RST_ACK = 0x02, 0x10, 0x18, 0x11, 0x14
ICMP, TCP, UDP = 1, 6, 17
_ports = itertools.count(40000)


def ping(src: IPv4Address | None, dst: IPv4Address, seq: int, *, reply: bool = False) -> bytes:
    return fake_tools.icmp_echo_frame(str(src or dst), str(dst), seq % 65536, reply=reply)


def checksum(data: bytes) -> int:
    total = sum(struct.unpack(f"!{(len(data) + 1) // 2}H", data + b"\0" * (len(data) % 2)))
    while total >> 16:
        total = (total & 0xFFFF) + (total >> 16)
    return ~total & 0xFFFF


def _ip(src: IPv4Address, dst: IPv4Address, protocol: int, segment: bytes) -> bytes:
    head = [0x45, 0, 20 + len(segment), 0, 0x4000, 64, protocol, 0, src.packed, dst.packed]
    head[7] = checksum(struct.pack("!BBHHHBBH4s4s", *head))
    macs = b"\x02\x42" + dst.packed + b"\x02\x42" + src.packed
    return macs + b"\x08\x00" + struct.pack("!BBHHHBBH4s4s", *head) + segment


def tcp(
    src: IPv4Address, sport: int, dst: IPv4Address, dport: int, seq: int, ack: int, flags: int,
    data: bytes = b"",
) -> bytes:  # fmt: skip
    def segment(check: int) -> bytes:
        return struct.pack("!HHIIBBHHH", sport, dport, seq, ack, 0x50, flags, 64240, check, 0)

    pseudo = src.packed + dst.packed + struct.pack("!BBH", 0, TCP, 20 + len(data))
    return _ip(src, dst, TCP, segment(checksum(pseudo + segment(0) + data)) + data)


def udp(src: IPv4Address, sport: int, dst: IPv4Address, dport: int, data: bytes) -> bytes:
    return _ip(src, dst, UDP, struct.pack("!HHHH", sport, dport, 8 + len(data), 0) + data)


class Talk:
    """One TCP connection, from the one who opens it."""

    def __init__(self, src: IPv4Address | None, dst: IPv4Address, port: int) -> None:
        self.src, self.dst, self.port = src or dst, dst, port
        self.sport = 40000 + next(_ports) % 20000
        self.mine, self.theirs = 1000, 5000

    def _up(self, flags: int, data: bytes = b"") -> bytes:
        frame = tcp(self.src, self.sport, self.dst, self.port, self.mine, self.theirs, flags, data)
        self.mine += len(data) + bool(flags & (SYN | 0x01))
        return frame

    def _down(self, flags: int, data: bytes = b"") -> bytes:
        frame = tcp(self.dst, self.port, self.src, self.sport, self.theirs, self.mine, flags, data)
        self.theirs += len(data) + bool(flags & (SYN | 0x01))
        return frame

    def syn(self) -> bytes:
        return self._up(SYN)

    def refused(self) -> bytes:
        return self._down(RST_ACK)

    def accepted(self) -> bytes:
        return self._down(SYN | ACK)

    def asks(self, text: str) -> list[bytes]:
        return [self._up(ACK), self._up(PSH_ACK, text.encode())]

    def answers(self, text: str) -> list[bytes]:
        data = text.encode()
        parts = [data[i : i + MSS] for i in range(0, len(data), MSS)]
        return [*(self._down(PSH_ACK, p) for p in parts), self._down(FIN_ACK)]

    def heard(self) -> bytes:
        return self._down(ACK)

    def closes(self) -> bytes:
        return self._up(FIN_ACK)


# ── capture filters ──
def matcher(words: list[str]) -> Callable[[bytes], bool]:
    """The simple capture filters: ``icmp``, ``tcp port 80``, ``host 10.0.1.5 and udp``…
    Raises ValueError for any other."""
    text = " ".join(words).strip()
    if not text:
        return lambda _frame: True
    tests: list[Callable[[tuple], bool]] = []
    for part in re.split(r"\s+and\s+|\s*&&\s*", text):
        m = re.fullmatch(
            r"(not\s+|!\s*)?(?:(icmp|tcp|udp|ip)(?:\s+port\s+(\d+))?"
            r"|(?:(src|dst)\s+)?(?:host\s+([\d.]+)|port\s+(\d+)))",
            part.strip(),
        )
        if m is None:
            raise ValueError(f"the demo can't filter by '{part}'")
        no, proto, pport, side, host, port = m.groups()
        tests.append(_test(bool(no), proto, pport or port, side, host))
    return lambda frame: all(t(_parts(frame)) for t in tests)


def _test(no: bool, proto: str | None, port: str | None, side: str | None, host: str | None):
    number = {"icmp": ICMP, "tcp": TCP, "udp": UDP}.get(proto or "")

    def ends(values: tuple) -> tuple:
        return values[:1] if side == "src" else values[1:] if side == "dst" else values

    def test(parts: tuple) -> bool:
        protocol, addresses, ports = parts
        ok = (number is None or protocol == number) and (not port or int(port) in ends(ports))
        ok = ok and (not host or host in ends(addresses))
        return ok != no

    return test


def _parts(frame: bytes) -> tuple[int, tuple[str, str], tuple[int, ...]]:
    protocol = frame[23]
    addresses = str(IPv4Address(frame[26:30])), str(IPv4Address(frame[30:34]))
    ports = struct.unpack("!HH", frame[34:38]) if protocol in (TCP, UDP) else ()
    return protocol, addresses, ports
