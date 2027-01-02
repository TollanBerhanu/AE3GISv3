"""What Modbus/TCP and IEC 60870-5-104 packets say about a process (pure; never raises).

These two carry a plant's readings and commands in the clear: a register, a breaker's
state. ``Watcher.look`` reads each packet of a capture, tells in words what it does, and
keeps the last value of every point it saw, who set it and what it was before. So
somebody who watches a link sees a breaker open, and which device told it to.

Enough for the traffic of a lab, not a dissector (the pcap opens in Wireshark): a message
split over two packets is skipped, and nothing is put back in order.
"""

from __future__ import annotations

import ipaddress
import struct
from collections import OrderedDict
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass, replace
from typing import Any

from domain.pcap import LINKTYPE_ETHERNET

MODBUS_PORT, IEC104_PORT = 502, 2404
MODBUS, IEC104 = "Modbus/TCP", "IEC-104"

MAX_POINTS = 1000
MAX_WAITING = 500  # Modbus requests whose answer didn't come yet
SAID_AT_ONCE = 4  # messages of one packet put in words


@dataclass
class Value:
    """The last known value of one point of one device."""

    device: str  # its address
    protocol: str
    unit: int  # Modbus unit, IEC-104 common address
    kind: str  # "Holding register", "Measured value"…
    number: int  # as on the wire, from 0 (Modbus); the object address (IEC-104)
    value: str
    seen_at: float
    before: str | None = None  # the value before it last changed
    changed_at: float | None = None
    set_by: str | None = None  # who last wrote it or commanded it
    set_at: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Said:
    """What one packet says."""

    text: str
    # It tells a device to do something: a write, a command.
    command: bool = False


Point = tuple[str, int, str]  # kind, number, value


def _u16(data: bytes, at: int) -> int:
    return struct.unpack_from("!H", data, at)[0]


def _registers(data: bytes) -> list[str]:
    return [str(v) for (v,) in struct.iter_unpack("!H", data[: len(data) & ~1])]


def _bits(data: bytes, count: int) -> list[str]:
    return ["On" if data[i // 8] >> (i % 8) & 1 else "Off" for i in range(count)]


def _range(kind: str, number: int, count: int) -> str:
    if count == 1:
        return f"{kind.lower()} {number}"
    return f"{kind.lower()}s {number}–{number + count - 1}"


def _listed(values: list[str]) -> str:
    return ", ".join(values[:4]) + (", …" if len(values) > 4 else "")


# ── Modbus/TCP ──

_TABLES = {1: "Coil", 2: "Discrete input", 3: "Holding register", 4: "Input register"}
_WRITES = {5: "Coil", 6: "Holding register", 15: "Coil", 16: "Holding register"}
_OTHER = {
    7: "Read exception status",
    8: "Diagnostics",
    17: "Report server ID",
    22: "Mask write register",
    23: "Read and write registers",
    43: "Read device identification",
}
_CHANGES = {22, 23}
_REFUSALS = {
    1: "function not supported",
    2: "no such address",
    3: "value not allowed",
    4: "device failure",
    5: "accepted, still at it",
    6: "device busy",
    10: "gateway has no path",
    11: "no answer from the device",
}


@dataclass
class _Asked:
    function: int
    number: int = 0
    count: int = 0
    values: list[str] | None = None  # of a write


def _modbus_request(pdu: bytes) -> _Asked:
    fc = pdu[0]
    if fc in _TABLES:
        return _Asked(fc, _u16(pdu, 1), _u16(pdu, 3))
    if fc == 5:
        return _Asked(fc, _u16(pdu, 1), 1, ["On" if _u16(pdu, 3) == 0xFF00 else "Off"])
    if fc == 6:
        return _Asked(fc, _u16(pdu, 1), 1, _registers(pdu[3:5]))
    if fc in (15, 16):
        count, data = _u16(pdu, 3), pdu[6 : 6 + pdu[5]]
        return _Asked(fc, _u16(pdu, 1), count, _bits(data, count) if fc == 15 else _registers(data))
    return _Asked(fc)


def _frames(data: bytes) -> Iterator[tuple[int, int, bytes]]:
    """The whole Modbus messages in a packet: transaction, unit, what they say."""
    while len(data) >= 8:
        transaction, protocol, length, unit = struct.unpack_from("!HHHB", data)
        if protocol or not 2 <= length <= 254 or len(data) < 6 + length:
            return
        yield transaction, unit, data[7 : 6 + length]
        data = data[6 + length :]


# ── IEC 60870-5-104 ──


def _single(d: bytes) -> str:
    return _quality("On" if d[0] & 1 else "Off", d[0])


def _double(d: bytes) -> str:
    return _quality(("Between", "Off", "On", "Faulty")[d[0] & 3], d[0])


def _quality(value: str, quality: int) -> str:
    return f"{value} (invalid)" if quality & 0x80 else value


def _normalized(d: bytes) -> str:
    return f"{struct.unpack_from('<h', d)[0] / 32768:.4g}"


def _scaled(d: bytes) -> str:
    return str(struct.unpack_from("<h", d)[0])


def _float(d: bytes) -> str:
    return f"{struct.unpack_from('<f', d)[0]:.5g}"


def _with_quality(read: Callable[[bytes], str], at: int) -> Callable[[bytes], str]:
    return lambda d: _quality(read(d), d[at])


@dataclass(frozen=True)
class _Type:
    kind: str
    size: int  # of one element, a time of its own included
    read: Callable[[bytes], str]
    command: bool = False
    asks_at: int = 0  # of a command: the byte whose top bit says "would you?"


_READINGS = {
    1: _Type("Single point", 1, _single),
    3: _Type("Double point", 1, _double),
    5: _Type("Step position", 2, lambda d: str((d[0] & 0x7F) - (d[0] & 0x40) * 2)),
    7: _Type("Bit string", 5, lambda d: f"0x{struct.unpack_from('<I', d)[0]:08x}"),
    9: _Type("Measured value", 3, _with_quality(_normalized, 2)),
    11: _Type("Measured value", 3, _with_quality(_scaled, 2)),
    13: _Type("Measured value", 5, _with_quality(_float, 4)),
    15: _Type("Counter", 5, lambda d: str(struct.unpack_from("<i", d)[0])),
}
_COMMANDS = {
    45: _Type("Single command", 1, lambda d: "On" if d[0] & 1 else "Off", True),
    46: _Type("Double command", 1, lambda d: ("?", "Off", "On", "?")[d[0] & 3], True),
    47: _Type("Step command", 1, lambda d: ("?", "Lower", "Higher", "?")[d[0] & 3], True),
    48: _Type("Set point", 3, _normalized, True, 2),
    49: _Type("Set point", 3, _scaled, True, 2),
    50: _Type("Set point", 5, _float, True, 4),
}


def _timed(types: dict[int, _Type], twins: dict[int, int]) -> dict[int, _Type]:
    """The same with a seven-byte time behind the value."""
    return {t: replace(types[b], size=types[b].size + 7) for t, b in twins.items()}


_ELEMENTS = {
    **_READINGS,
    **_COMMANDS,
    **_timed(_READINGS, {30: 1, 31: 3, 32: 5, 33: 7, 34: 9, 35: 11, 36: 13, 37: 15}),
    **_timed(_COMMANDS, {58: 45, 59: 46, 60: 47, 61: 48, 62: 49, 63: 50}),
}
_SYSTEM = {
    70: "End of initialization",
    100: "Interrogation: asks for every value",
    101: "Asks for every counter",
    102: "Read",
    103: "Sets the clock",
    105: "Resets the station",
    107: "Test",
}
_CHANGES_STATION = {105}  # not the clock: everyone who connects sets it
_CONTROL = {
    0x07: "Start of data transfer",
    0x0B: "Start confirmed",
    0x13: "Stop of data transfer",
    0x23: "Stop confirmed",
    0x43: "Still there?",
    0x83: "Still here",
}
# Why it is sent.
_ACTIVATION, _CONFIRMED, _DEACTIVATION, _STOPPED, _OVER = 6, 7, 8, 9, 10


def _objects(asdu: bytes, of: _Type) -> Iterator[tuple[int, bytes]]:
    count, sequence, at = asdu[1] & 0x7F, asdu[1] & 0x80, 6
    number = 0
    for i in range(count):
        if i == 0 or not sequence:
            number = int.from_bytes(asdu[at : at + 3], "little")
            at += 3
        element = asdu[at : at + of.size]
        if len(element) < of.size:
            return
        yield number + (i if sequence else 0), element
        at += of.size


class Watcher:
    """Reads a capture's packets in order and keeps the last value of every point."""

    def __init__(self) -> None:
        self.values: dict[tuple[str, str, int, str, int], Value] = {}
        self.commands = 0
        self.full = False  # there were more points than are kept
        self.news: set[tuple[str, str, int, str, int]] = set()  # seen since `take_news`
        self._asked: OrderedDict[tuple[str, int, str, int, int], _Asked] = OrderedDict()

    def look(self, ts: float, data: bytes, linktype: int | None) -> Said | None:
        """What a packet says, or None when it is none of these."""
        try:
            return self._look(ts, data, linktype)
        except (struct.error, IndexError, ValueError):
            return None

    def take_news(self) -> dict[str, Any]:
        """The values that are new or were seen again since the last call, and how many
        commands there were in all."""
        keys, self.news = self.news, set()
        return {"values": [self.values[k].to_dict() for k in keys], "commands": self.commands}

    def everything(self) -> dict[str, Any]:
        return {"values": [v.to_dict() for v in self.values.values()], "commands": self.commands}

    def _look(self, ts: float, data: bytes, linktype: int | None) -> Said | None:
        # Most packets of a busy link are none of these: out as early as can be.
        if linktype != LINKTYPE_ETHERNET or data[12:14] != b"\x08\x00" or data[23] != 6:
            return None
        ip = 14
        tcp = ip + (data[ip] & 0x0F) * 4
        sport, dport = struct.unpack_from("!HH", data, tcp)
        if MODBUS_PORT not in (sport, dport) and IEC104_PORT not in (sport, dport):
            return None
        if _u16(data, ip + 6) & 0x1FFF:  # the rest of a fragmented packet
            return None
        payload = data[tcp + (data[tcp + 12] >> 4) * 4 : ip + _u16(data, ip + 2)]
        if not payload:
            return None
        src, dst = (str(ipaddress.IPv4Address(data[a : a + 4])) for a in (ip + 12, ip + 16))
        if MODBUS_PORT in (sport, dport):
            said = self._modbus(ts, src, sport, dst, dport, payload)
        else:
            said = self._iec104(ts, src, dst, payload, to_device=dport == IEC104_PORT)
        return _together(said)

    # ── Modbus ──
    def _modbus(
        self, ts: float, src: str, sport: int, dst: str, dport: int, payload: bytes
    ) -> list[Said]:
        said = []
        for transaction, unit, pdu in _frames(payload):
            if dport == MODBUS_PORT:
                asked = _modbus_request(pdu)
                self._asked[(src, sport, dst, transaction, unit)] = asked
                if len(self._asked) > MAX_WAITING:
                    self._asked.popitem(last=False)
                said.append(self._modbus_asks(asked))
            else:
                asked = self._asked.pop((dst, dport, src, transaction, unit), None)
                said.append(self._modbus_answers(ts, src, dst, unit, pdu, asked))
        return said

    def _modbus_asks(self, a: _Asked) -> Said:
        if a.function in _TABLES:
            return Said(f"Read {_range(_TABLES[a.function], a.number, a.count)}")
        if a.values is not None:
            what = _range(_WRITES[a.function], a.number, a.count)
            return self._command(f"Write {what} = {_listed(a.values)}")
        name = _OTHER.get(a.function, f"Function {a.function}")
        return self._command(name) if a.function in _CHANGES else Said(name)

    def _modbus_answers(
        self, ts: float, device: str, asker: str, unit: int, pdu: bytes, asked: _Asked | None
    ) -> Said:
        if pdu[0] & 0x80:
            return Said(f"Refused: {_REFUSALS.get(pdu[1], f'code {pdu[1]}')}")
        if asked is None or asked.function != pdu[0]:
            return Said("Answer")
        if asked.values is not None:
            kind, values, by = _WRITES[asked.function], asked.values, asker
        elif asked.function in _TABLES:
            kind, by = _TABLES[asked.function], None
            body = pdu[2 : 2 + pdu[1]]
            values = _bits(body, asked.count) if asked.function < 3 else _registers(body)
        else:
            return Said("Answer")
        for i, value in enumerate(values):
            self._keep(ts, device, MODBUS, unit, (kind, asked.number + i, value), by)
        what = _range(kind, asked.number, len(values))
        return Said(f"Written: {what}" if by else f"{what.capitalize()} = {_listed(values)}")

    # ── IEC-104 ──
    def _iec104(
        self, ts: float, src: str, dst: str, payload: bytes, *, to_device: bool
    ) -> list[Said]:
        said = []
        while len(payload) >= 6 and payload[0] == 0x68 and len(payload) >= 2 + payload[1]:
            apdu, payload = payload[2 : 2 + payload[1]], payload[2 + payload[1] :]
            if len(apdu) < 4:
                break
            if not apdu[0] & 1:
                said.append(self._asdu(ts, src, dst, apdu[4:], to_device))
            elif apdu[0] & 3 == 1:
                said.append(Said("Received"))
            else:
                said.append(Said(_CONTROL.get(apdu[0], "Control")))
        return said

    def _asdu(self, ts: float, src: str, dst: str, asdu: bytes, to_device: bool) -> Said:
        type_id, why, refused = asdu[0], asdu[2] & 0x3F, bool(asdu[2] & 0x40)
        station = int.from_bytes(asdu[4:6], "little")
        of = _ELEMENTS.get(type_id)
        if of is None:
            name = _SYSTEM.get(type_id, f"Type {type_id}")
            if why == _ACTIVATION and to_device and type_id in _CHANGES_STATION:
                return self._command(name)
            return Said(name + _answer(why, refused))
        objects = [(n, e, of.read(e)) for n, e in _objects(asdu, of)]
        text = _listed([f"{of.kind} {n} = {v}" for n, _, v in objects])
        if not of.command:
            for number, _, value in objects:
                self._keep(ts, src, IEC104, station, (of.kind, number, value), None)
            return Said(text)
        if why == _ACTIVATION and to_device:
            # Some devices want to be asked first whether they would (select), then told.
            selected = any(e[of.asks_at] & 0x80 for _, e, _ in objects)
            return Said(f"{text} (asks first)") if selected else self._command(text)
        if why == _CONFIRMED and not refused:
            for number, _, value in objects:
                self._keep(ts, src, IEC104, station, (of.kind, number, value), dst)
        return Said(text + _answer(why, refused))

    def _command(self, text: str) -> Said:
        self.commands += 1
        return Said(text, command=True)

    def _keep(
        self, ts: float, device: str, protocol: str, unit: int, point: Point, by: str | None
    ) -> None:
        kind, number, value = point
        key = (device, protocol, unit, kind, number)
        known = self.values.get(key)
        if known is None:
            if len(self.values) >= MAX_POINTS:
                self.full = True
                return
            known = Value(device, protocol, unit, kind, number, value, ts)
            self.values[key] = known
        elif known.value != value:
            known.before, known.value, known.changed_at = known.value, value, ts
        known.seen_at = ts
        if by:
            known.set_by, known.set_at = by, ts
        self.news.add(key)


def _answer(why: int, refused: bool) -> str:
    if why in (_CONFIRMED, _STOPPED):
        return ": refused" if refused else ": accepted"
    return ": done" if why == _OVER else ""


def _together(said: list[Said]) -> Said | None:
    if not said:
        return None
    text = " · ".join(s.text for s in said[:SAID_AT_ONCE])
    if len(said) > SAID_AT_ONCE:
        text += f" · and {len(said) - SAID_AT_ONCE} more"
    return Said(text, any(s.command for s in said))
