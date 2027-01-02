"""Modbus/TCP and IEC-104 packets in words, and the last value of every point."""

import struct
from ipaddress import IPv4Address

from domain import process_values
from domain.pcap import LINKTYPE_ETHERNET
from domain.process_values import Watcher

HMI, PLC, ATTACKER = "10.0.3.30", "10.0.3.50", "10.0.5.10"


def packet(src, sport, dst, dport, payload, *, proto=6, pad=b"") -> bytes:
    tcp = struct.pack("!HHIIBBHHH", sport, dport, 1, 1, 5 << 4, 0x18, 512, 0, 0) + payload
    ip = struct.pack("!BBHHHBBH", 0x45, 0, 20 + len(tcp), 1, 0, 64, proto, 0)
    ip += IPv4Address(src).packed + IPv4Address(dst).packed
    return b"\x02" * 12 + b"\x08\x00" + ip + tcp + pad


def modbus(transaction, pdu, unit=1) -> bytes:
    return struct.pack("!HHHB", transaction, 0, len(pdu) + 1, unit) + pdu


class Line:
    """A watched link; the clock goes up by one with every packet."""

    def __init__(self, port):
        self.port, self.watcher, self.now = port, Watcher(), 0.0

    def ask(self, payload, by=HMI, to=PLC, sport=40000):
        return self._look(packet(by, sport, to, self.port, payload))

    def answer(self, payload, to=HMI, by=PLC, dport=40000, **kw):
        return self._look(packet(by, self.port, to, dport, payload, **kw))

    def _look(self, data):
        self.now += 1
        said = self.watcher.look(self.now, data, LINKTYPE_ETHERNET)
        return said and (said.text, said.command)

    def value(self, kind, number):
        (found,) = [v for v in self.watcher.values.values() if (v.kind, v.number) == (kind, number)]
        return found


# ── Modbus ──


def test_a_register_that_is_read_then_written():
    line = Line(502)
    assert line.ask(modbus(7, b"\x03\x00\x04\x00\x02")) == ("Read holding registers 4–5", False)
    assert line.answer(modbus(7, b"\x03\x04\x00\x32\x00\x07"), pad=b"\0" * 6) == (
        "Holding registers 4–5 = 50, 7",
        False,
    )
    v = line.value("Holding register", 4)
    assert (v.device, v.unit, v.value, v.seen_at) == (PLC, 1, "50", 2.0)
    assert (v.before, v.changed_at, v.set_by) == (None, None, None)

    # Somebody else writes it. It counts once the device says so.
    write = modbus(7, b"\x06\x00\x04\x00\x5a")
    assert line.ask(write, by=ATTACKER) == ("Write holding register 4 = 90", True)
    assert v.value == "50"
    assert line.answer(write, to=ATTACKER) == ("Written: holding register 4", False)
    assert (v.value, v.before, v.changed_at, v.set_by, v.set_at) == ("90", "50", 4.0, ATTACKER, 4.0)

    # Read again, unchanged: still who set it and when it changed.
    line.ask(modbus(8, b"\x03\x00\x04\x00\x01"))
    line.answer(modbus(8, b"\x03\x02\x00\x5a"))
    assert (v.seen_at, v.changed_at, v.set_by) == (6.0, 4.0, ATTACKER)
    assert line.watcher.commands == 1


def test_coils_and_a_refused_write():
    line = Line(502)
    line.ask(modbus(1, b"\x01\x00\x00\x00\x0a"))
    line.answer(modbus(1, b"\x01\x02\x05\x02"))
    assert [line.value("Coil", i).value for i in (0, 1, 2, 9)] == ["On", "Off", "On", "On"]
    assert line.ask(modbus(2, b"\x05\x00\x01\xff\x00")) == ("Write coil 1 = On", True)
    assert line.answer(modbus(2, b"\x85\x02")) == ("Refused: no such address", False)
    assert line.value("Coil", 1).value == "Off"
    several = modbus(3, b"\x0f\x00\x00\x00\x0a\x02\xff\x03")
    assert line.ask(several)[0] == "Write coils 0–9 = On, On, On, On, …"
    line.answer(modbus(3, b"\x0f\x00\x00\x00\x0a"))
    assert line.value("Coil", 1).value == "On"
    registers = modbus(4, b"\x10\x00\x01\x00\x02\x04\x00\x01\x00\x02")
    assert line.ask(registers)[0] == "Write holding registers 1–2 = 1, 2"


def test_two_requests_in_one_packet_and_two_askers_with_the_same_number():
    line = Line(502)
    two = modbus(1, b"\x04\x00\x00\x00\x01") + modbus(2, b"\x02\x00\x03\x00\x01")
    assert line.ask(two)[0] == "Read input register 0 · Read discrete input 3"
    line.ask(modbus(1, b"\x04\x00\x63\x00\x01"), by=ATTACKER)
    line.answer(modbus(1, b"\x04\x02\x00\x01"), to=ATTACKER)
    line.answer(modbus(1, b"\x04\x02\x00\x02"))
    assert line.value("Input register", 99).value == "1"
    assert line.value("Input register", 0).value == "2"


def test_an_answer_whose_question_was_not_seen_says_no_more_than_that():
    line = Line(502)
    assert line.answer(modbus(9, b"\x03\x02\x00\x01")) == ("Answer", False)
    assert not line.watcher.values


# ── IEC-104 ──


def iec(type_id, cause, objects, *, sequence=False, station=1) -> bytes:
    """Objects: (address, element); with ``sequence`` only the first address is sent."""
    body = b""
    for i, (number, element) in enumerate(objects):
        body += (number.to_bytes(3, "little") if i == 0 or not sequence else b"") + element
    count = len(objects) | (0x80 if sequence else 0)
    asdu = bytes([type_id, count, cause, 0]) + station.to_bytes(2, "little") + body
    return bytes([0x68, 4 + len(asdu), 0, 0, 0, 0]) + asdu


def test_a_breaker_is_opened():
    line = Line(2404)
    assert line.answer(iec(1, 20, [(1001, b"\x01")])) == ("Single point 1001 = On", False)
    trip = iec(45, 6, [(5001, b"\x00")])
    assert line.ask(trip, by=ATTACKER) == ("Single command 5001 = Off", True)
    assert line.answer(iec(45, 7, [(5001, b"\x00")]), to=ATTACKER) == (
        "Single command 5001 = Off: accepted",
        False,
    )
    time = b"\x00" * 7
    line.answer(iec(30, 3, [(1001, b"\x00" + time)]))
    command, breaker = line.value("Single command", 5001), line.value("Single point", 1001)
    assert (command.value, command.set_by, command.device) == ("Off", ATTACKER, PLC)
    assert (breaker.value, breaker.before, breaker.changed_at, breaker.set_by) == (
        "Off",
        "On",
        4.0,
        None,
    )
    assert line.answer(iec(45, 10, [(5001, b"\x00")]), to=ATTACKER)[0].endswith(": done")


def test_a_command_that_is_refused_or_only_asked_about_sets_nothing():
    line = Line(2404)
    assert line.ask(iec(46, 6, [(7, b"\x82")])) == ("Double command 7 = On (asks first)", False)
    assert line.answer(iec(46, 0x47, [(7, b"\x02")]))[0] == "Double command 7 = On: refused"
    set_point = struct.pack("<f", 12.5)
    assert line.ask(iec(50, 6, [(8, set_point + b"\x80")]))[0].endswith("(asks first)")
    assert line.ask(iec(63, 6, [(8, set_point + b"\x00" + b"\x80" * 7)])) == (
        "Set point 8 = 12.5",
        True,
    )
    assert not line.watcher.values


def test_measured_values():
    line = Line(2404)
    line.answer(iec(13, 3, [(10, struct.pack("<f", 49.97) + b"\x00")]))
    line.answer(iec(9, 3, [(11, struct.pack("<h", -16384) + b"\x80")]))
    row = [(20, struct.pack("<h", 5) + b"\0"), (21, struct.pack("<h", -6) + b"\0")]
    assert line.answer(iec(11, 3, row, sequence=True))[0] == (
        "Measured value 20 = 5, Measured value 21 = -6"
    )
    got = [line.value("Measured value", n).value for n in (10, 11, 20, 21)]
    assert got == ["49.97", "-0.5 (invalid)", "5", "-6"]
    line.answer(iec(5, 3, [(30, b"\x7f\x00")]))
    line.answer(iec(3, 3, [(31, b"\x02")]))
    assert line.value("Step position", 30).value == "-1"
    assert line.value("Double point", 31).value == "On"


def test_what_keeps_the_connection_going():
    line = Line(2404)
    start, ack = b"\x68\x04\x07\x00\x00\x00", b"\x68\x04\x01\x00\x02\x00"
    everything = iec(100, 6, [(0, b"\x14")])
    assert line.ask(start + ack + everything) == (
        "Start of data transfer · Received · Interrogation: asks for every value",
        False,
    )
    assert line.answer(iec(100, 7, [(0, b"\x14")]))[0].endswith(": accepted")
    # Everyone who connects sets the clock: nothing to watch for.
    assert line.ask(iec(103, 6, [(0, b"\x00" * 7)])) == ("Sets the clock", False)
    assert line.ask(iec(105, 6, [(0, b"\x01")])) == ("Resets the station", True)


# ── everything else ──


def test_other_packets_and_broken_ones_are_left_alone():
    line = Line(502)
    w = line.watcher
    web = packet(HMI, 40000, PLC, 80, b"GET / HTTP/1.1")
    assert w.look(1.0, web, LINKTYPE_ETHERNET) is None
    assert w.look(1.0, packet(HMI, 40000, PLC, 502, b""), LINKTYPE_ETHERNET) is None
    assert w.look(1.0, packet(HMI, 1, PLC, 502, b"x" * 12, proto=17), LINKTYPE_ETHERNET) is None
    for port, message in (
        (502, modbus(1, b"\x10\x00\x01\x00\x02\x04\x00\x01\x00\x02")),
        (2404, iec(50, 6, [(8, b"\0" * 5), (9, b"\0" * 5)])),
    ):
        whole = packet(HMI, 40000, PLC, port, message)
        assert w.look(1.0, whole, 113) is None
        for end in range(len(whole)):
            w.look(1.0, whole[:end], LINKTYPE_ETHERNET)
        for at in range(54, len(whole)):
            w.look(1.0, whole[:at] + b"\xff" + whole[at + 1 :], LINKTYPE_ETHERNET)


def test_what_is_kept_is_bounded(monkeypatch):
    monkeypatch.setattr(process_values, "MAX_POINTS", 3)
    monkeypatch.setattr(process_values, "MAX_WAITING", 2)
    line = Line(502)
    for i in range(5):
        line.ask(modbus(i, b"\x03\x00\x00\x00\x05"))
    assert len(line.watcher._asked) == 2
    line.answer(modbus(4, b"\x03\x0a" + b"\x00\x01" * 5))
    assert len(line.watcher.values) == 3 and line.watcher.full


def test_it_tells_what_is_new_once():
    line = Line(502)
    line.ask(modbus(1, b"\x03\x00\x04\x00\x01"))
    line.answer(modbus(1, b"\x03\x02\x00\x32"))
    news = line.watcher.take_news()
    (value,) = news["values"]
    assert news == line.watcher.everything()
    assert (value["kind"], value["number"], value["value"]) == ("Holding register", 4, "50")
    assert line.watcher.take_news() == {"values": [], "commands": 0}
