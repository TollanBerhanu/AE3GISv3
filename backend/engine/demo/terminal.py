"""The terminal of a simulated device: the line editor a browser's xterm types into.

It prints the same prompt markers as a real lab's shells (``engine/terminal.py``), so
tutorials know when a command is over.
"""

from __future__ import annotations

import asyncio
import posixpath
import re

from engine.demo.commands import PROGRAMS
from engine.demo.node import Node
from engine.demo.shell import BadSyntax, Incomplete, Shell, Streams, parse
from engine.terminal import SHELL_OVER, prompt_name

STARTED = "\x1b]133;C\x07"
MORE = "\x1b]133;P;k=s\x07"
KEY = re.compile(r"\x1b(?:\[[\d;]*[A-Za-z~]|O[A-Z]|[bfd\x7f])|.", re.DOTALL)
WELCOME = (
    "\x1b[2mA simulated device: its network, routes and files behave like a real lab's,\n"
    "with the basic programs only. Type 'help' to see them.\x1b[0m\n"
)


def ended(code: int) -> str:
    return f"\x1b]133;D;{code}\x07"


class Terminal:
    """``engine.base.Shell`` in a simulated device."""

    def __init__(self, node: Node, name: str = "") -> None:
        self.node = node
        self.name = prompt_name(name) or node.plan.machine_name
        self.shell = Shell(node, interactive=True)
        self.cols = 80
        self._printed: asyncio.Queue[str] = asyncio.Queue()
        self._keys: asyncio.Queue[str] = asyncio.Queue()
        self.stop: asyncio.Event | None = None  # what runs in the foreground
        # The line being typed, the cursor in it, and the lines before it that
        # belong to the same command.
        self.line, self.at, self.before = "", 0, ""
        self.back = 0  # how far back in the history
        self._typing = asyncio.ensure_future(self._session())
        self._open = asyncio.ensure_future(self._stay_open())

    def out(self, text: str) -> None:
        self._printed.put_nowait(text.replace("\n", "\r\n"))

    # ── the shell, as the app sees it ──
    async def read(self) -> bytes:
        if self._open.done() and self._printed.empty():
            return b""
        text = await self._printed.get()
        while not self._printed.empty():
            text += self._printed.get_nowait()
        return text.encode()

    def write(self, data: bytes) -> None:
        for key in KEY.findall(data.decode("utf-8", "ignore")):
            if key == "\x03" and self.stop:
                self.out("^C")
                self.stop.set()
                while not self._keys.empty():
                    self._keys.get_nowait()
            else:
                self._keys.put_nowait(key)

    def resize(self, cols: int, rows: int) -> None:
        self.cols = max(cols, 10)

    async def hang_up(self, *, if_idle: bool = False) -> bool:
        if if_idle and self._in_background():
            return False
        if self.stop:
            self.stop.set()
        self._typing.cancel()
        return True

    async def close(self) -> None:
        for task in (self._typing, self._open):
            task.cancel()

    def _in_background(self) -> bool:
        return any(job.running for job in self.shell.jobs)

    async def _stay_open(self) -> None:
        """Until the shell ended and what it put in the background too, or the lab did."""
        gone = asyncio.ensure_future(self.node.gone.wait())
        try:
            await asyncio.wait({self._typing, gone}, return_when=asyncio.FIRST_COMPLETED)
            self.out(SHELL_OVER.decode())
            while self._in_background() and not gone.done():
                await asyncio.wait({gone}, timeout=0.5)
        finally:
            gone.cancel()
            self._typing.cancel()
            self._printed.put_nowait("")  # wakes ``read``

    async def _session(self) -> None:
        self.out(WELCOME)
        self._ask()
        while not self.shell.over:
            key = await self._keys.get()
            if key in "\r\n":
                await self._enter()
            elif key == "\x04" and not self.line:
                if not self.before:
                    self.out("exit\n")
                    return
            else:
                self._edit(key)

    async def _enter(self) -> None:
        self._go(len(self.line))
        self.out("\n")
        text = self.before + self.line
        self.line, self.at, self.back = "", 0, 0
        try:
            parse(text)
        except Incomplete:
            self.before = text + "\n"
            self.out(f"> {MORE}")
            return
        except BadSyntax:
            pass  # the shell says what is wrong
        self.before = ""
        if text.strip():
            self.shell.history.append(text)
            self.out(STARTED)
            self.stop = asyncio.Event()
            # Ctrl-C ends the command, also one that doesn't wait for it.
            await self.shell.run(text, Streams(self.out, self.out, self.stop))
            if self.stop.is_set():
                self.out("\n")
            self.stop = None
        if not self.shell.over:
            self._ask()

    # ── the line ──
    @property
    def prompt(self) -> str:
        return f"root@{self.name}:{self.shell.cwd}# "

    def _ask(self) -> None:
        self.out(ended(self.shell.code) + self.prompt)

    def _start(self) -> int:
        """The column the line starts in."""
        return 2 if self.before else len(self.prompt)

    def _go(self, to: int) -> None:
        """Move the cursor, over the lines of the screen the text wraps to."""
        start = self._start()
        (row, _), (new_row, col) = divmod(start + self.at, self.cols), divmod(start + to, self.cols)
        if new_row != row:
            self.out(f"\x1b[{abs(new_row - row)}{'A' if new_row < row else 'B'}")
        self.out("\r" + (f"\x1b[{col}C" if col else ""))
        self.at = to

    def _set(self, line: str, at: int, *, since: int = 0) -> None:
        """Show another line; nothing before ``since`` changed."""
        since = min(since, self.at, at)
        self._go(since)
        self.line = line
        self.out(line[since:])
        if (self._start() + len(line)) % self.cols == 0:
            self.out(" \r")  # the screen only wraps with the next letter
        self.out("\x1b[J")
        self.at = len(line)
        if at != self.at:
            self._go(at)

    def _edit(self, key: str) -> None:
        line, at = self.line, self.at
        word = len(line[:at].rstrip().rpartition(" ")[0])
        word += 1 if word else 0
        if key in ("\x7f", "\x08"):
            if at:
                self._set(line[: at - 1] + line[at:], at - 1, since=at - 1)
        elif key == "\x1b[3~" or key == "\x04":
            self._set(line[:at] + line[at + 1 :], at, since=at)
        elif key in ("\x1b[D", "\x1bOD", "\x02"):
            self._go(max(at - 1, 0))
        elif key in ("\x1b[C", "\x1bOC", "\x06"):
            self._go(min(at + 1, len(line)))
        elif key in ("\x1b[H", "\x1bOH", "\x1b[1~", "\x01"):
            self._go(0)
        elif key in ("\x1b[F", "\x1bOF", "\x1b[4~", "\x05"):
            self._go(len(line))
        elif key in ("\x1b[1;5D", "\x1b[1;3D", "\x1bb"):
            self._go(word)
        elif key in ("\x1b[1;5C", "\x1b[1;3C", "\x1bf"):
            m = re.match(r"\s*\S*", line[at:])
            self._go(at + (m.end() if m else 0))
        elif key in ("\x1b[A", "\x1bOA", "\x10"):
            self._recall(self.back + 1)
        elif key in ("\x1b[B", "\x1bOB", "\x0e"):
            self._recall(self.back - 1)
        elif key == "\x0b":
            self._set(line[:at], at, since=at)
        elif key == "\x15":
            self._set(line[at:], 0)
        elif key in ("\x17", "\x1b\x7f"):
            self._set(line[:word] + line[at:], word, since=word)
        elif key == "\x0c":
            self.out("\x1b[H\x1b[2J" + ("> " if self.before else self.prompt))
            self.at = 0
            self._set(line, at)
        elif key == "\x03":
            self._go(len(line))
            self.out("^C\n")
            self.line, self.at, self.before, self.back = "", 0, "", 0
            self.shell.code = 130
            self._ask()
        elif key == "\t":
            self._complete()
        elif key >= " ":
            if at == len(line) and (self._start() + at + 1) % self.cols:
                self.line, self.at = line + key, at + 1
                self.out(key)
            else:
                self._set(line[:at] + key + line[at:], at + 1, since=at)

    def _recall(self, back: int) -> None:
        past = self.shell.history
        if not 0 <= back <= len(past):
            return
        self.back = back
        line = past[-back].replace("\n", " ") if back else ""
        self._set(line, len(line))

    def _complete(self) -> None:
        start = max(self.line.rfind(c, 0, self.at) for c in " ;|&>()") + 1
        typed = self.line[start : self.at]
        folder, name = posixpath.split(typed)
        files = self.node.files
        inside = self.shell.path(folder or ".")
        found = [n for n in files.listed(inside) if n.startswith(name)]
        found = [n + "/" if files.is_dir(posixpath.join(inside, n)) else n + " " for n in found]
        first = not re.sub(r".*[;|&(]", "", self.line[:start]).strip()
        if first and not folder:
            found = sorted(p + " " for p in PROGRAMS if p.startswith(name) and p[0].isalpha())
        if not found or not typed:
            return
        common = posixpath.commonprefix(found)
        if len(common) > len(name):
            add = common[len(name) :]
            at = self.at
            self._set(self.line[:at] + add + self.line[at:], at + len(add), since=at)
        elif len(found) > 1:
            line, at = self.line, self.at
            self._go(len(line))
            self.out("\n" + "  ".join(f.strip() for f in found) + "\n")
            self.out("> " if self.before else self.prompt)
            self.at = 0
            self._set(line, at)
