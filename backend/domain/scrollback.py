"""The last part of what a terminal printed (pure), for whoever comes back to it.

Besides the bytes it keeps what they no longer tell once the start is dropped: the
screen modes switched on there (an editor's own screen, a hidden cursor), and whether a
command holds the shell, from its prompt markers (``engine/terminal.py``).
"""

from __future__ import annotations

import re
from collections import deque

KEEP = 256 * 1024

# A prompt marker, or modes being switched ("h") on or ("l") off.
_SEQUENCE = re.compile(
    rb"\x1b(?:\]133;([A-Z])(?:;(-?\d*))?[^\x07\x1b]*(?:\x07|\x1b\\)|\[\?([\d;]+)([hl]))"
)
_LONGEST = 64  # bytes of one that may still be incomplete
_LONGEST_LINE = 4096
# The modes that change what the screen shows or what the keys send: arrow keys, line
# wrapping, the cursor, another screen, the mouse, bracketed paste.
_MODES = frozenset(b"1 7 25 47 1000 1002 1003 1004 1006 1047 1049 2004".split())
_OTHER_SCREEN = frozenset(b"47 1047 1049".split())


class Scrollback:
    def __init__(self, keep: int = KEEP) -> None:
        self._keep = keep
        self._parts: deque[tuple[bytes, dict[bytes, bytes]]] = deque()  # and the modes after it
        self._size = 0
        self._dropped: dict[bytes, bytes] | None = None  # the modes where what is kept starts
        self._modes: dict[bytes, bytes] = {}
        self._unfinished = b""
        # What the prompt markers say: there are any, a command holds the shell, how the
        # last one ended, the shell itself has ended.
        self.markers = self.busy = self.over = False
        self.exit: int | None = None
        self._says_start = False

    def add(self, data: bytes) -> None:
        self._scan(self._unfinished + data)
        self._parts.append((data, self._modes))
        self._size += len(data)
        while len(self._parts) > 1 and self._size - len(self._parts[0][0]) >= self._keep:
            first, self._dropped = self._parts.popleft()
            self._size -= len(first)

    def _scan(self, text: bytes) -> None:
        for found in _SEQUENCE.finditer(text):
            marker, value, modes, switch = found.groups()
            if modes:
                wanted = {m: switch for m in modes.split(b";") if m in _MODES}
                self._modes = self._modes | wanted
            elif marker == b"X":
                self.over, self.busy = True, False
            else:
                self.markers = True
                if marker == b"C":
                    self._says_start = self.busy = True
                elif marker == b"D":
                    self.busy = False
                    self.exit = int(value) if value and value != b"-" else None
        last = text.rfind(b"\x1b", -_LONGEST)
        complete = last < 0 or _SEQUENCE.match(text, last)
        self._unfinished = b"" if complete else text[last:]

    def typed(self, data: bytes) -> None:
        """BusyBox's shell says when its prompt is back, not when a command starts."""
        if self.markers and not self._says_start and b"\r" in data:
            self.busy = True

    @property
    def other_screen(self) -> bool:
        """An editor or a pager has the whole screen; it draws it again when resized."""
        return any(self._modes.get(m) == b"h" for m in _OTHER_SCREEN)

    def replay(self) -> bytes:
        """What brings a fresh terminal to where this one is, as well as can be."""
        kept = b"".join(data for data, _ in self._parts)
        if self._dropped is None:
            return kept
        # From the start of a line, not the middle of a letter or of a colour.
        line = kept.find(b"\n", 0, _LONGEST_LINE) + 1
        modes = b"".join(b"\x1b[?" + m + switch for m, switch in self._dropped.items())
        return modes + kept[line:]
