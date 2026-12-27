"""Network conditions of a link: delay, jitter, loss and bandwidth (pure).

A connection may carry ``conditions`` in the topology JSON::

    {"delayMs": 40, "jitterMs": 2, "lossPct": 0.1, "rateMbit": 100}

Every field is optional and applies each way: both ends of the link get the
same NetEm queue on their interface, so a ping crosses the delay twice. A
missing or zero field means "not limited". This module reads that object, and
turns it into the ``tc`` command lines that set or clear it.
"""

from __future__ import annotations

import math
from typing import Any

from domain.topology import Json, iter_connections

Conditions = dict[str, float]

KEY = "conditions"
# Field -> (largest value, what it is called in messages).
LIMITS: dict[str, tuple[float, str]] = {
    "delayMs": (10_000, "delay (ms)"),
    "jitterMs": (10_000, "jitter (ms)"),
    "lossPct": (100, "loss (%)"),
    "rateMbit": (10_000, "bandwidth (Mbit/s)"),
}
MIN_RATE_MBIT = 0.001

# NetEm always gets a rate. Without one, jitter reorders packets (each is
# released at its own time), which no single link does and which TCP reads as
# loss; and replacing a queue that had a rate with one that names none keeps
# the old rate. An unlimited link is therefore one far faster than a lab's.
UNLIMITED_MBIT = 10_000
# NetEm drops what does not fit its queue, and the packets it is delaying count.
# Size it for the link: what is in flight plus this much waiting.
_QUEUE_MS = 100
_QUEUE_SIZING_MBIT = 1_000  # what an unlimited link is assumed to carry
_PACKET_BITS = 1500 * 8
_MIN_QUEUE = 50


def parse(raw: Any) -> Conditions | None:
    """The conditions in ``raw`` without its zero fields; ``None`` if none are
    set. Raises ``ValueError`` saying what is wrong."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("conditions must be an object")
    out: Conditions = {}
    for key, (top, label) in LIMITS.items():
        value = raw.get(key)
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise ValueError(f"{label} must be a number")
        if not math.isfinite(value) or not 0 <= value <= top:
            raise ValueError(f"{label} must be between 0 and {top:g}")
        if value:
            out[key] = value
    if out.get("jitterMs", 0) > out.get("delayMs", 0):
        raise ValueError("jitter (ms) can't be more than the delay")
    if 0 < out.get("rateMbit", 1) < MIN_RATE_MBIT:
        raise ValueError(f"bandwidth (Mbit/s) must be at least {MIN_RATE_MBIT:g}")
    return out or None


def of_connection(conn: Json) -> Conditions | None:
    """A connection's conditions; unreadable ones count as none (validation
    reports them)."""
    try:
        return parse(conn.get(KEY))
    except ValueError:
        return None


def by_connection(data: Json) -> dict[str, Conditions | None]:
    """Every connection id of the topology with its conditions."""
    return {
        ref.conn["id"]: of_connection(ref.conn)
        for ref in iter_connections(data)
        if isinstance(ref.conn.get("id"), str)
    }


def _num(value: float) -> str:
    return f"{value:.6f}".rstrip("0").rstrip(".")


def _queue_packets(c: Conditions) -> int:
    held_ms = c.get("delayMs", 0) + c.get("jitterMs", 0) + _QUEUE_MS
    rate = min(c.get("rateMbit", _QUEUE_SIZING_MBIT), _QUEUE_SIZING_MBIT)
    return max(_MIN_QUEUE, math.ceil(rate * 1000 * held_ms / _PACKET_BITS))


def set_argv(interface: str, c: Conditions) -> list[str]:
    """The command that puts ``c`` on an interface, replacing what was there.
    It names every parameter, so nothing of an earlier setting stays."""
    return [
        *("tc", "qdisc", "replace", "dev", interface, "root", "netem"),
        *("limit", str(_queue_packets(c))),
        *("delay", f"{_num(c.get('delayMs', 0))}ms", f"{_num(c.get('jitterMs', 0))}ms"),
        *("loss", f"{_num(c.get('lossPct', 0))}%"),
        *("rate", f"{_num(c.get('rateMbit', UNLIMITED_MBIT) * 1000)}kbit"),
    ]


def clear_argv(interface: str) -> list[str]:
    """The command that gives an interface its default queue back."""
    return ["tc", "qdisc", "del", "dev", interface, "root"]


def clab_flags(c: Conditions) -> str:
    """The same conditions as flags of ``containerlab tools netem set``."""
    flags = []
    if "delayMs" in c:
        flags.append(f"--delay {_num(c['delayMs'])}ms")
    if "jitterMs" in c:
        flags.append(f"--jitter {_num(c['jitterMs'])}ms")
    if "lossPct" in c:
        flags.append(f"--loss {_num(c['lossPct'])}")
    if "rateMbit" in c:
        flags.append(f"--rate {math.ceil(c['rateMbit'] * 1000)}")
    return " ".join(flags)


def nothing_to_clear(output: str) -> bool:
    """``clear_argv`` failed because the interface has its default queue."""
    return "handle of zero" in output or "No such file or directory" in output


def explain_failure(output: str) -> str:
    """What to tell the user when ``tc`` refused."""
    if "qdisc kind is unknown" in output:
        return (
            "The Docker host's kernel has no NetEm (the sch_netem module), "
            "so links run without their conditions"
        )
    lines = [ln.strip() for ln in output.splitlines() if ln.strip()]
    return f"tc failed: {lines[-1]}" if lines else "tc failed"


def describe(c: Conditions | None) -> str:
    """One line for logs and the agent: ``40 ms ± 2 ms, 1% loss, 10 Mbit/s``."""
    if not c:
        return "none"
    parts = []
    if "delayMs" in c:
        jitter = f" ± {_num(c['jitterMs'])} ms" if "jitterMs" in c else ""
        parts.append(f"{_num(c['delayMs'])} ms{jitter} each way")
    if "lossPct" in c:
        parts.append(f"{_num(c['lossPct'])}% loss")
    if "rateMbit" in c:
        parts.append(f"{_num(c['rateMbit'])} Mbit/s")
    return ", ".join(parts)
