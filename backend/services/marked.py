"""Process markers: commands AE3GIS starts in lab nodes, found again by environment.

A background run's items and a dataset recording's blocks run their command as
``env AE3GIS_BG=<value> sh -lc …``: ``env`` puts the marker in the shell's own
environment (``/proc/<pid>/environ``), so the shell and everything it starts
carry it, including what detached itself (``&``, ``nohup``) or outlived a
backend restart. ``kill_marked`` finds those by scanning ``/proc`` inside the
node and kills them: every marked process, those of one value, or of values
sharing a prefix (a recording's ``ds-<job>-`` blocks).

The scan is plain ``sh`` + ``tr`` + ``grep`` (present in every node image) and
skips its own shell. Values are restricted to ``[A-Za-z0-9._-]`` so they are
safe inside the single-quoted grep pattern.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
from typing import Any

from engine.base import EngineState

MARKER = "AE3GIS_BG"
PARALLEL = 8  # nodes scanned at once by ``kill_marked``
_VALUE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


def check_value(value: str) -> str:
    if not _VALUE.match(value):
        raise ValueError(f"Invalid marker value: {value!r}")
    return value


def argv_for(command: str) -> list[str]:
    """Run the command line through the node's shell (``sh`` is universal; it
    handles pipes and redirects)."""
    return ["sh", "-lc", command]


def marked_argv(value: str, command: str) -> list[str]:
    """Run ``command`` through the node's shell, ``value`` marking that shell's
    own environment (and so everything it starts)."""
    return ["env", f"{MARKER}={check_value(value)}", *argv_for(command)]


def kill_script(value: str | None = None, *, prefix: bool = False) -> str:
    """A shell loop killing the node's marked processes: all of them (no
    value), exactly ``value``, or every value starting with it (``prefix``)."""
    if value is None:
        match = f"grep -q '^{MARKER}='"
    elif prefix:
        escaped = check_value(value).replace(".", "\\.")
        match = f"grep -q '^{MARKER}={escaped}'"
    else:
        match = f"grep -qxF '{MARKER}={check_value(value)}'"
    return (
        'for p in /proc/[0-9]*; do [ "$p" = "/proc/$$" ] && continue; '
        f"tr '\\0' '\\n' <\"$p/environ\" 2>/dev/null | {match} "
        '&& kill "${p#/proc/}" 2>/dev/null; done; true'
    )


async def kill_marked(
    engine: Any,
    state: EngineState,
    node_ids: list[str],
    value: str | None = None,
    *,
    prefix: bool = False,
    timeout: float = 5.0,
    parallel: int = PARALLEL,
) -> None:
    """Kill marked processes in each node, ``parallel`` nodes at a time (a
    thousand at once would hold every thread of the app's executor). Best
    effort: a node that is down, or lacks ``tr``/``grep``, is skipped."""
    script = kill_script(value, prefix=prefix)
    gate = asyncio.Semaphore(max(parallel, 1))

    async def one(node_id: str) -> None:
        async with gate:
            with contextlib.suppress(Exception):
                await engine.exec_output(state, node_id, ["sh", "-c", script], timeout=timeout)

    await asyncio.gather(*(one(n) for n in dict.fromkeys(node_ids)))
