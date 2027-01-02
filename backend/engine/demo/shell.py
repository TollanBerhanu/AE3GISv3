"""The shell of a simulated device: enough of ``sh`` for what people type in a lesson.

Quotes, ``$NAME`` and ``$(…)``, ``;`` ``&&`` ``||`` ``|`` ``&`` ``( … )`` and redirections.
Loops and functions aren't there, and it says so instead of doing something else.
"""

from __future__ import annotations

import asyncio
import fnmatch
import posixpath
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from engine.demo.node import HOME, Node, NoSuchFile

NOT_FOUND = 127
INTERRUPTED = 130
SETTLE_S = 0.01  # a program put in the background has started, a killed one ended
OPERATORS = ("&&", "||", ">>", ";", "|", "&", "(", ")", ">", "<", "\n")
# `2>&1`, `2>/dev/null`, `&>file`
_FD = re.compile(r"(?:([12&])?(>>|>)(?:&([12]))?)")
KEYWORDS = {"for", "while", "until", "if", "case", "function", "do", "done", "then", "fi", "{", "}"}


class Incomplete(Exception):
    """The rest of the command is still to come (an open quote, a trailing ``&&``)."""


class BadSyntax(Exception):
    pass


@dataclass
class Command:
    words: list[str]
    redirects: list[tuple[str, str, str]] = field(default_factory=list)  # fd, ">"|">>", target
    stdin: str | None = None
    group: list[Any] | None = None  # ( … )


@dataclass
class Streams:
    out: Callable[[str], None]
    err: Callable[[str], None]
    stop: asyncio.Event
    stdin: str | None = None

    async def sleep(self, seconds: float) -> bool:
        """Wait; True when told to stop meanwhile."""
        try:
            await asyncio.wait_for(self.stop.wait(), timeout=max(seconds, 0))
            return True
        except TimeoutError:
            return False


def split(line: str) -> list[str]:
    """Words (quotes kept) and operators."""
    tokens: list[str] = []
    word = ""
    i = 0

    def end_word() -> None:
        nonlocal word
        if word:
            tokens.append(word)
        word = ""

    while i < len(line):
        c = line[i]
        if c == "\\":
            if i + 1 >= len(line):
                raise Incomplete
            if line[i + 1] != "\n":
                word += line[i : i + 2]
            i += 2
            continue
        if c in "'\"":
            end = i + 1
            while end < len(line) and line[end] != c:
                end += 2 if c == '"' and line[end] == "\\" else 1
            if end >= len(line):
                raise Incomplete
            word += line[i : end + 1]
            i = end + 1
            continue
        if line.startswith("$(", i):
            end = _closing(line, i + 1)
            word += line[i : end + 1]
            i = end + 1
            continue
        if c == "#" and not word:
            i = line.find("\n", i) if "\n" in line[i:] else len(line)
            continue
        fd = _FD.match(line, i)
        if fd and (c == ">" or (not word and line[i + 1 : i + 2] == ">")):
            end_word()
            tokens.append(fd.group(0))
            i = fd.end()
            continue
        if line.startswith("<<", i):
            raise BadSyntax("here-documents (<<) aren't simulated here. Use echo")
        op = next((o for o in OPERATORS if line.startswith(o, i)), None)
        if op:
            end_word()
            tokens.append(";" if op == "\n" else op)
            i += len(op)
            continue
        if c.isspace():
            end_word()
        else:
            word += c
        i += 1
    end_word()
    return tokens


def _closing(line: str, at: int) -> int:
    depth = 0
    for i in range(at, len(line)):
        depth += {"(": 1, ")": -1}.get(line[i], 0)
        if depth == 0:
            return i
    raise Incomplete


def parse(line: str) -> list[Any]:
    """``[(joined by, [command, …] piped together, in the background?), …]``."""
    tokens = split(line)
    found, rest = _list(tokens, 0)
    if rest < len(tokens):
        raise BadSyntax(f"syntax error near unexpected token `{tokens[rest]}'")
    return found


def _list(tokens: list[str], i: int) -> tuple[list[Any], int]:
    out: list[Any] = []
    joined = ";"
    while i < len(tokens) and tokens[i] != ")":
        if tokens[i] == ";":
            i, joined = i + 1, ";"
            continue
        pipe: list[Command] = []
        while True:
            command, i = _command(tokens, i)
            pipe.append(command)
            if i < len(tokens) and tokens[i] == "|":
                i += 1
                if i >= len(tokens):
                    raise Incomplete
                continue
            break
        op = tokens[i] if i < len(tokens) else ";"
        out.append((joined, pipe, op == "&"))
        if op in ("&&", "||"):
            joined = op
            i += 1
            while i < len(tokens) and tokens[i] == ";":
                i += 1
            if i >= len(tokens):
                raise Incomplete
        elif op in (";", "&"):
            joined = ";"
            i += 1
    return out, i


def _command(tokens: list[str], i: int) -> tuple[Command, int]:
    command = Command([])
    if i < len(tokens) and tokens[i] == "(":
        command.group, i = _list(tokens, i + 1)
        if i >= len(tokens):
            raise Incomplete
        i += 1
    while i < len(tokens):
        t = tokens[i]
        fd = _FD.fullmatch(t)
        if fd:
            which = fd.group(1) or "1"
            if fd.group(3):
                command.redirects.append((which, "&", fd.group(3)))
                i += 1
                continue
            if i + 1 >= len(tokens) or tokens[i + 1] in OPERATORS:
                raise BadSyntax("syntax error near unexpected token `newline'")
            command.redirects.append((which, fd.group(2), tokens[i + 1]))
            i += 2
        elif t == "<":
            if i + 1 >= len(tokens):
                raise BadSyntax("syntax error near unexpected token `newline'")
            command.stdin = tokens[i + 1]
            i += 2
        elif t in OPERATORS:
            break
        elif command.group is not None:
            raise BadSyntax(f"syntax error near unexpected token `{t}'")
        elif not command.words and t in KEYWORDS:
            raise BadSyntax("loops and conditions aren't simulated here. Run the lines one by one")
        else:
            command.words.append(t)
            i += 1
    if not command.words and command.group is None and not command.redirects:
        near = tokens[i] if i < len(tokens) else "newline"
        raise BadSyntax(f"syntax error near unexpected token `{near}'")
    return command, i


@dataclass
class Job:
    """Something put in the background with ``&``."""

    text: str
    stop: asyncio.Event
    running: bool = True


class Shell:
    """One session: where it is, its variables, and the last exit code."""

    def __init__(self, node: Node, *, marker: str | None = None, interactive: bool = False) -> None:
        self.node, self.marker, self.interactive = node, marker, interactive
        self.cwd = "/"
        self.old = self.cwd
        self.env = {"HOME": HOME, "USER": "root", "PATH": "/usr/bin:/bin", "SHELL": "/bin/bash"}
        self.env["HOSTNAME"] = node.plan.machine_name
        self.code = 0
        self.history: list[str] = []
        self.jobs: list[Job] = []
        self.over = False  # `exit`

    def path(self, name: str) -> str:
        if name == "~" or name.startswith("~/"):
            name = HOME + name[1:]
        return posixpath.normpath(posixpath.join(self.cwd, name)).replace("//", "/")

    # ── running ──
    async def run(self, line: str, io: Streams) -> int:
        try:
            todo = parse(line)
        except (BadSyntax, Incomplete) as exc:
            io.err(f"sh: {str(exc) or 'syntax error: unexpected end of file'}\n")
            self.code = 2
            return 2
        return await self._run_list(todo, io)

    async def _run_list(self, todo: list[Any], io: Streams) -> int:
        for joined, pipe, background in todo:
            if self.over or io.stop.is_set():
                break
            if (joined == "&&" and self.code) or (joined == "||" and not self.code):
                continue
            if background:
                await self._in_background(pipe, io)
                self.code = 0
            else:
                self.code = await self._run_pipe(pipe, io)
        return self.code

    async def _in_background(self, pipe: list[Command], io: Streams) -> None:
        """It goes on by itself, also when the terminal closes."""
        aside = Shell(self.node, marker=self.marker)
        aside.cwd, aside.env = self.cwd, dict(self.env)
        shown = self.interactive
        own = Streams(io.out if shown else _nowhere, io.err if shown else _nowhere, asyncio.Event())
        if shown:
            self.jobs.append(Job(" | ".join(" ".join(c.words) or "( … )" for c in pipe), own.stop))
            io.out(f"[{len(self.jobs)}] {self.node.next_pid}\n")
        task = asyncio.ensure_future(aside._run_pipe(pipe, own))
        _keep(task)
        if shown:
            job = self.jobs[-1]
            task.add_done_callback(lambda _t: setattr(job, "running", False))
        await asyncio.sleep(SETTLE_S)

    async def _run_pipe(self, pipe: list[Command], io: Streams) -> int:
        code, text = 0, io.stdin
        for i, command in enumerate(pipe):
            if i == len(pipe) - 1:
                return await self._run_one(command, Streams(io.out, io.err, io.stop, text))
            caught: list[str] = []
            code = await self._run_one(command, Streams(caught.append, io.err, io.stop, text))
            text = "".join(caught)
        return code

    async def _run_one(self, command: Command, io: Streams) -> int:
        from engine.demo.commands import find

        files = self.node.files
        try:
            if command.stdin is not None:
                name = (await self.expand([command.stdin], io))[0]
                try:
                    io.stdin = files.read(self.path(name))
                except NoSuchFile as exc:
                    raise NoSuchFile(f"{name}: {exc}") from exc
            io = await self._redirected(command, io)
        except NoSuchFile as exc:
            io.err(f"sh: {exc}\n")
            return 1
        if command.group is not None:
            inner = Shell(self.node, marker=self.marker)
            inner.cwd, inner.env = self.cwd, dict(self.env)
            return await inner._run_list(command.group, io)
        words = await self.expand(command.words, io)
        while words and re.match(r"[A-Za-z_]\w*=", words[0]):
            name, _, value = words.pop(0).partition("=")
            self.env[name] = value
        if not words:
            return 0
        run = find(words[0])
        if run is None:
            io.err(
                f"{words[0]}: not in this demo. A real lab runs the real program; "
                "'help' lists what works here.\n"
            )
            return NOT_FOUND
        return await run(self, words, io)

    async def _redirected(self, command: Command, io: Streams) -> Streams:
        out, err = io.out, io.err
        for fd, how, target in command.redirects:
            if how == "&":
                out, err = (err, err) if fd == "1" else (out, out)
                continue
            name = (await self.expand([target], io))[0]
            path = self.path(name)
            try:
                self.node.files.write(path, "", append=how == ">>")
            except NoSuchFile as exc:
                raise NoSuchFile(f"{name}: {exc}") from exc

            def write(text: str, path: str = path) -> None:
                self.node.files.write(path, text, append=True)

            if fd in ("1", "&"):
                out = write
            if fd in ("2", "&"):
                err = write
        return Streams(out, err, io.stop, io.stdin)

    # ── filling in ──
    async def expand(self, words: list[str], io: Streams) -> list[str]:
        out: list[str] = []
        for raw in words:
            text, quoted = await self._expand_word(raw, io)
            if quoted:
                out.append(text)
            elif re.search(r"[*?\[]", text):
                out += self._glob(text) or [text]
            elif "$" in raw:  # what a variable or a command gave is words again
                out += text.split()
            else:
                out.append(text)
        return out

    async def _expand_word(self, raw: str, io: Streams) -> tuple[str, bool]:
        out, i, quoted = "", 0, False
        if raw == "~" or raw.startswith("~/"):
            out, i = HOME, 1
        inside = False  # "…"
        while i < len(raw):
            c = raw[i]
            if c == "'" and not inside:
                end = raw.index("'", i + 1)
                out += raw[i + 1 : end]
                i, quoted = end + 1, True
            elif c == '"':
                inside, quoted = not inside, True
                i += 1
            elif c == "\\":
                keep = inside and raw[i + 1] not in '"\\$`'
                out += raw[i : i + 2] if keep else raw[i + 1]
                i += 2
            elif raw.startswith("$(", i):
                end = _closing(raw, i + 1)
                caught: list[str] = []
                aside = Shell(self.node, marker=self.marker)
                aside.cwd, aside.env = self.cwd, dict(self.env)
                await aside.run(raw[i + 2 : end], Streams(caught.append, io.err, io.stop))
                out += "".join(caught).rstrip("\n")
                i = end + 1
            elif c == "$" and (m := re.match(r"\$(?:(\w+|\?)|\{(\w+)\})", raw[i:])):
                name = m.group(1) or m.group(2)
                out += str(self.code) if name == "?" else self.env.get(name, "")
                i += m.end()
            else:
                out += c
                i += 1
        return out, quoted

    def _glob(self, pattern: str) -> list[str]:
        folder, name = posixpath.split(pattern)
        found = fnmatch.filter(self.node.files.listed(self.path(folder or ".")), name)
        return [posixpath.join(folder, f) for f in found if not f.startswith(".")]


def _nowhere(_text: str) -> None:
    pass


_tasks: set[asyncio.Future] = set()


def _keep(task: asyncio.Future) -> None:
    """A task nobody waits for must still be referenced somewhere."""
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
