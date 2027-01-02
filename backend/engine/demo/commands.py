"""The programs of a simulated device. Each prints what the real one prints, as far
as a lesson looks at it; an option it doesn't know is refused rather than ignored."""

from __future__ import annotations

import asyncio
import posixpath
import re
import time
from collections.abc import Awaitable, Callable
from contextlib import contextmanager
from datetime import UTC, datetime
from ipaddress import AddressValueError, IPv4Address, IPv4Interface, NetmaskValueError
from urllib.parse import urlsplit

from engine.demo import frames
from engine.demo.net import Route, Way, network
from engine.demo.node import NoSuchFile, Proc
from engine.demo.shell import INTERRUPTED, NOT_FOUND, SETTLE_S, Shell, Streams

Program = Callable[[Shell, list[str], Streams], Awaitable[int]]
PROGRAMS: dict[str, Program] = {}
HELP: dict[str, str] = {}


def program(*names: str, says: str = "") -> Callable[[Program], Program]:
    def keep(fn: Program) -> Program:
        for name in names:
            PROGRAMS[name] = fn
        if says:
            HELP[names[0]] = says
        return fn

    return keep


def find(name: str) -> Program | None:
    return PROGRAMS.get(posixpath.basename(name) if name.startswith("/") else name)


@contextmanager
def running(sh: Shell, words: list[str], io: Streams):
    """In the device's process list for as long as it takes."""
    proc = sh.node.start(posixpath.basename(words[0]), " ".join(words), io.stop, sh.marker)
    try:
        yield proc
    finally:
        sh.node.procs.pop(proc.pid, None)


def options(
    words: list[str], flags: str = "", valued: str = ""
) -> tuple[dict[str, str | bool], list[str], str]:
    """Short options, the other words, and the first option that isn't known."""
    found: dict[str, str | bool] = {}
    rest: list[str] = []
    i = 1
    while i < len(words):
        w = words[i]
        i += 1
        if not w.startswith("-") or w == "-":
            rest.append(w)
            continue
        for at, c in enumerate(w[1:], start=1):
            if c in valued:
                value = w[at + 1 :]
                if not value and i < len(words):
                    value, i = words[i], i + 1
                found[c] = value
                break
            if c not in flags:
                return found, rest, w
            found[c] = True
    return found, rest, ""


def refused(io: Streams, name: str, option: str) -> int:
    io.err(f"{name}: '{option}' isn't simulated here\n")
    return 2


# ── the shell's own ──


@program("help", "?", says="this list")
async def _help(_sh: Shell, _words: list[str], io: Streams) -> int:
    io.out("This is a simulated device: the network, its routes and your files behave like a\n")
    io.out("real lab's, but only these programs are here:\n\n")
    for name, says in sorted(HELP.items()):
        io.out(f"  {name:<12} {says}\n")
    io.out("\nA lab on a real host runs real containers, with everything in their images.\n")
    return 0


@program("echo", says="print text, e.g. echo hello > file")
async def _echo(_sh: Shell, words: list[str], io: Streams) -> int:
    bare = words[1:2] == ["-n"]
    io.out(" ".join(words[2 if bare else 1 :]) + ("" if bare else "\n"))
    return 0


@program(":", "true")
async def _true(_sh: Shell, _words: list[str], _io: Streams) -> int:
    return 0


@program("false")
async def _false(_sh: Shell, _words: list[str], _io: Streams) -> int:
    return 1


@program("exit", "logout", says="leave the shell")
async def _exit(sh: Shell, words: list[str], _io: Streams) -> int:
    sh.over = True
    return int(words[1]) if len(words) > 1 and words[1].isdigit() else sh.code


@program("clear", "reset")
async def _clear(_sh: Shell, _words: list[str], io: Streams) -> int:
    io.out("\x1b[H\x1b[2J\x1b[3J")
    return 0


@program("history", says="what you typed before")
async def _history(sh: Shell, _words: list[str], io: Streams) -> int:
    for i, line in enumerate(sh.history, start=1):
        io.out(f"{i:>5}  {line}\n")
    return 0


@program("export")
async def _export(sh: Shell, words: list[str], _io: Streams) -> int:
    for w in words[1:]:
        name, eq, value = w.partition("=")
        if eq:
            sh.env[name] = value
    return 0


@program("env", "printenv")
async def _env(sh: Shell, words: list[str], io: Streams) -> int:
    rest = words[1:]
    while rest and "=" in rest[0]:
        rest.pop(0)
    if rest:
        return await delegate(sh, rest, io)
    io.out("".join(f"{k}={v}\n" for k, v in sh.env.items()))
    return 0


@program("jobs", says="what runs in the background")
async def _jobs(sh: Shell, _words: list[str], io: Streams) -> int:
    for i, job in enumerate(sh.jobs, start=1):
        if job.running:
            io.out(f"[{i}]   Running                 {job.text} &\n")
    return 0


async def delegate(sh: Shell, words: list[str], io: Streams) -> int:
    run = find(words[0]) if words else None
    if run is None:
        io.err(f"{words[0] if words else ''}: not in this demo ('help' lists what is)\n")
        return NOT_FOUND
    return await run(sh, words, io)


@program("nohup", "sudo", "setsid", "exec", "command")
async def _through(sh: Shell, words: list[str], io: Streams) -> int:
    return await delegate(sh, words[1:], io)


@program("sh", "bash")
async def _sh(sh: Shell, words: list[str], io: Streams) -> int:
    if len(words) >= 3 and re.fullmatch(r"-l?c", words[1]):
        inner = Shell(sh.node, marker=sh.marker)
        inner.cwd, inner.env = sh.cwd, dict(sh.env)
        return await inner.run(words[2], io)
    if len(words) > 1 and not words[1].startswith("-"):
        try:
            script = sh.node.files.read(sh.path(words[1]))
        except NoSuchFile as exc:
            io.err(f"{words[0]}: {words[1]}: {exc}\n")
            return NOT_FOUND
        inner = Shell(sh.node, marker=sh.marker)
        inner.cwd, inner.env = sh.cwd, dict(sh.env)
        return await inner.run(script, io)
    return 0


@program("sleep", says="wait, e.g. sleep 5")
async def _sleep(sh: Shell, words: list[str], io: Streams) -> int:
    m = re.fullmatch(r"([\d.]+)([smh]?)", words[1]) if len(words) > 1 else None
    if m is None:
        io.err("sleep: how long?\n")
        return 1
    with running(sh, words, io):
        seconds = float(m.group(1)) * {"m": 60, "h": 3600}.get(m.group(2), 1)
        return INTERRUPTED if await io.sleep(seconds) else 0


@program("date", says="the time")
async def _date(_sh: Shell, _words: list[str], io: Streams) -> int:
    io.out(datetime.now(UTC).strftime("%a %b %e %H:%M:%S UTC %Y\n"))
    return 0


# ── files ──


@program("pwd", says="the folder you are in")
async def _pwd(sh: Shell, _words: list[str], io: Streams) -> int:
    io.out(sh.cwd + "\n")
    return 0


@program("cd", says="go to a folder")
async def _cd(sh: Shell, words: list[str], io: Streams) -> int:
    to = words[1] if len(words) > 1 else "~"
    at = sh.old if to == "-" else sh.path(to)
    if not sh.node.files.is_dir(at):
        what = "Not a directory" if sh.node.files.exists(at) else "No such file or directory"
        io.err(f"cd: {to}: {what}\n")
        return 1
    sh.old, sh.cwd = sh.cwd, at
    return 0


@program("ls", says="the files in a folder (-l, -a)")
async def _ls(sh: Shell, words: list[str], io: Streams) -> int:
    found, rest, bad = options(words, "lahtr1R")
    if bad:
        return refused(io, "ls", bad)
    files, code = sh.node.files, 0
    day = datetime.now(UTC).strftime("%b %e %H:%M")

    def row(at: str, name: str) -> str:
        if not found.get("l"):
            return name
        if files.is_dir(at):
            return f"drwxr-xr-x 2 root root 4096 {day} {name}"
        return f"-rw-r--r-- 1 root root {len(files.text[at].encode()):>4} {day} {name}"

    for name in rest or ["."]:
        at = sh.path(name)
        if not files.exists(at):
            io.err(f"ls: cannot access '{name}': No such file or directory\n")
            code = 2
            continue
        if not files.is_dir(at):
            io.out(row(at, name) + "\n")
            continue
        if len(rest) > 1:
            io.out(f"{name}:\n")
        inside = [n for n in files.listed(at) if found.get("a") or not n.startswith(".")]
        if found.get("l") or found.get("1"):
            if found.get("l"):
                io.out("total 0\n" if not inside else f"total {4 * len(inside)}\n")
            io.out("".join(row(posixpath.join(at, n), n) + "\n" for n in inside))
        elif inside:
            io.out("  ".join(inside) + "\n")
    return code


def given(sh: Shell, names: list[str], io: Streams, who: str) -> tuple[list[tuple[str, str]], int]:
    """The files' names and texts, or what was piped in."""
    if not names:
        return [("-", io.stdin or "")], 0
    out, code = [], 0
    for name in names:
        try:
            out.append((name, sh.node.files.read(sh.path(name))))
        except NoSuchFile as exc:
            io.err(f"{who}: {name}: {exc}\n")
            code = 1
    return out, code


@program("cat", "less", "more", says="show a file")
async def _cat(sh: Shell, words: list[str], io: Streams) -> int:
    found, code = given(sh, [w for w in words[1:] if not w.startswith("-")], io, words[0])
    for _, text in found:
        io.out(text)
    return code


@program("head", says="the first lines (-n 5)")
@program("tail", says="the last lines (-n 5)")
async def _ends(sh: Shell, words: list[str], io: Streams) -> int:
    words = [words[0], *(f"-n{w[1:]}" if re.fullmatch(r"-\d+", w) else w for w in words[1:])]
    found, rest, bad = options(words, "", "n")
    if bad or not str(found.get("n", "10")).isdigit():
        return refused(io, words[0], bad or str(found["n"]))
    n = int(found.get("n", 10))
    texts, code = given(sh, rest, io, words[0])
    for _, text in texts:
        lines = text.splitlines(keepends=True)
        io.out("".join(lines[:n] if words[0] == "head" else lines[-n:] if n else []))
    return code


@program("grep", says="the lines with a text (-i, -v, -c, -n)")
async def _grep(sh: Shell, words: list[str], io: Streams) -> int:
    found, rest, bad = options(words, "ivcnqEFrR")
    if bad or not rest:
        return refused(io, "grep", bad or "no text to look for")
    wanted = re.escape(rest[0]) if found.get("F") else rest[0]
    names = rest[1:]
    if (found.get("r") or found.get("R")) and names:
        under = [sh.path(n).rstrip("/") + "/" for n in names]
        names = [p for p in sorted(sh.node.files.text) if any(p.startswith(u) for u in under)]
    try:
        pattern = re.compile(wanted, re.IGNORECASE if found.get("i") else 0)
    except re.error:
        return refused(io, "grep", rest[0])
    texts, code = given(sh, names, io, "grep")
    hits = 0
    for name, text in texts:
        lines = [
            (i, line)
            for i, line in enumerate(text.splitlines(), start=1)
            if bool(pattern.search(line)) != bool(found.get("v"))
        ]
        hits += len(lines)
        front = f"{name}:" if len(texts) > 1 else ""
        if found.get("c"):
            io.out(f"{front}{len(lines)}\n")
        elif not found.get("q"):
            for i, line in lines:
                io.out(f"{front}{f'{i}:' if found.get('n') else ''}{line}\n")
    return 2 if code else 0 if hits else 1


@program("wc", says="count lines, words and letters")
async def _wc(sh: Shell, words: list[str], io: Streams) -> int:
    found, rest, bad = options(words, "lwc")
    if bad:
        return refused(io, "wc", bad)
    texts, code = given(sh, rest, io, "wc")
    for name, text in texts:
        sizes = {"l": text.count("\n"), "w": len(text.split()), "c": len(text.encode())}
        shown = [str(v) for k, v in sizes.items() if found.get(k) or not found]
        io.out(" ".join(shown + ([name] if name != "-" else [])) + "\n")
    return code


@program("mkdir", says="make a folder (-p)")
async def _mkdir(sh: Shell, words: list[str], io: Streams) -> int:
    found, rest, bad = options(words, "pv")
    if bad or not rest:
        return refused(io, "mkdir", bad or "no folder named")
    for name in rest:
        at = sh.path(name)
        if sh.node.files.exists(at) and not found.get("p"):
            io.err(f"mkdir: cannot create directory '{name}': File exists\n")
            return 1
        if not found.get("p") and not sh.node.files.is_dir(posixpath.dirname(at)):
            io.err(f"mkdir: cannot create directory '{name}': No such file or directory\n")
            return 1
        sh.node.files.mkdir(at)
    return 0


@program("touch", says="make an empty file")
async def _touch(sh: Shell, words: list[str], io: Streams) -> int:
    for name in words[1:]:
        try:
            sh.node.files.write(sh.path(name), "", append=True)
        except NoSuchFile as exc:
            if not sh.node.files.is_dir(sh.path(name)):
                io.err(f"touch: cannot touch '{name}': {exc}\n")
                return 1
    return 0


@program("rm", "rmdir", says="remove a file (-r for a folder)")
async def _rm(sh: Shell, words: list[str], io: Streams) -> int:
    found, rest, bad = options(words, "rRfv")
    if bad:
        return refused(io, words[0], bad)
    for name in rest:
        at, files = sh.path(name), sh.node.files
        if not files.exists(at):
            if not found.get("f"):
                io.err(f"rm: cannot remove '{name}': No such file or directory\n")
                return 1
        elif files.is_dir(at) and not (found.get("r") or found.get("R") or words[0] == "rmdir"):
            io.err(f"rm: cannot remove '{name}': Is a directory\n")
            return 1
        else:
            files.remove(at)
    return 0


@program("cp", says="copy a file")
@program("mv", says="move or rename a file")
async def _copy(sh: Shell, words: list[str], io: Streams) -> int:
    names = [w for w in words[1:] if not w.startswith("-")]
    if len(names) != 2:
        io.err(f"{words[0]}: name a file and where it goes\n")
        return 1
    files, source, to = sh.node.files, sh.path(names[0]), sh.path(names[1])
    if files.is_dir(to):
        to = posixpath.join(to, posixpath.basename(source))
    try:
        files.write(to, files.read(source))
    except NoSuchFile as exc:
        io.err(f"{words[0]}: {names[0]}: {exc}\n")
        return 1
    if words[0] == "mv" and to != source:
        files.remove(source)
    return 0


@program("nano", "vi", "vim")
async def _editor(_sh: Shell, words: list[str], io: Streams) -> int:
    io.err(
        f"{words[0]}: there is no editor here. Write a file with echo, e.g. echo hello > page.html\n"
    )
    return 1


# ── the device ──


@program("hostname", says="the device's name")
async def _hostname(sh: Shell, words: list[str], io: Streams) -> int:
    if words[1:] in (["-I"], ["-i"]):
        found = [str(a.ip) for i in sh.node.host.ifaces.values() for a in i.addresses]
        io.out(" ".join(found) + "\n")
    else:
        io.out(sh.node.plan.machine_name + "\n")
    return 0


@program("whoami", says="who you are")
async def _whoami(_sh: Shell, _words: list[str], io: Streams) -> int:
    io.out("root\n")
    return 0


@program("id")
async def _id(_sh: Shell, _words: list[str], io: Streams) -> int:
    io.out("uid=0(root) gid=0(root) groups=0(root)\n")
    return 0


@program("uname")
async def _uname(sh: Shell, words: list[str], io: Streams) -> int:
    name = sh.node.plan.machine_name
    io.out(f"Linux {name} 6.8.0-demo #1 SMP x86_64 GNU/Linux\n" if "-a" in words else "Linux\n")
    return 0


@program("ps", says="what runs here")
async def _ps(sh: Shell, _words: list[str], io: Streams) -> int:
    io.out("    PID TTY          TIME CMD\n      1 ?        00:00:00 init\n")
    for p in sh.node.procs.values():
        io.out(f"{p.pid:>7} ?        00:00:00 {p.cmdline}\n")
    return 0


@program("kill", says="end a process by its number, or %1 for a job")
async def _kill(sh: Shell, words: list[str], io: Streams) -> int:
    for w in (w for w in words[1:] if not w.startswith("-")):
        if w.startswith("%") and w[1:].isdigit() and 0 < int(w[1:]) <= len(sh.jobs):
            sh.jobs[int(w[1:]) - 1].stop.set()
            continue
        proc = sh.node.procs.get(int(w)) if w.isdigit() else None
        if proc is None:
            io.err(f"kill: ({w}) - No such process\n")
            return 1
        sh.node.end(proc)
    await asyncio.sleep(SETTLE_S)
    return 0


@program("pkill", "killall", says="end processes by name")
async def _pkill(sh: Shell, words: list[str], _io: Streams) -> int:
    names = [w for w in words[1:] if not w.startswith("-")]
    hit = [
        p
        for p in sh.node.procs.values()
        if any(n in (p.cmdline if "-f" in words else p.name) for n in names)
    ]
    for p in hit:
        sh.node.end(p)
    await asyncio.sleep(SETTLE_S)
    return 0 if hit else 1


@program("ss", "netstat", says="the ports that are open")
async def _ss(sh: Shell, _words: list[str], io: Streams) -> int:
    io.out("Netid  State   Local Address:Port   Process\n")
    for p in sh.node.procs.values():
        if p.port:
            at = f"0.0.0.0:{p.port}"
            io.out(f"tcp    LISTEN  {at:<20} {p.name} (pid {p.pid})\n")
    return 0


# ── the network ──


@program("ip", says="addresses and routes: ip address, ip route, ip link")
async def _ip(sh: Shell, words: list[str], io: Streams) -> int:
    brief = any(w in ("-br", "-brief") for w in words)
    rest = [w for w in words[1:] if w not in ("-br", "-brief", "-4", "-c", "-color")]
    what = rest[0] if rest else ""
    verb = rest[1] if len(rest) > 1 else "show"
    args = rest[2:]
    try:
        if what and "address".startswith(what):
            return _ip_address(sh, verb, args, io, brief)
        if what and "route".startswith(what):
            return _ip_route(sh, verb, args, io)
        if what and "link".startswith(what):
            return _ip_link(sh, verb, args, io, brief)
    except (AddressValueError, NetmaskValueError, ValueError, IndexError):
        io.err(f'Error: can\'t read "{" ".join(rest)}"\n')
        return 1
    return refused(io, "ip", what or "without a word after it")


def _named(args: list[str]) -> str | None:
    args = [a for a in args if a not in ("dev", "show", "list")]
    return args[0] if args else None


def _ip_address(sh: Shell, verb: str, args: list[str], io: Streams, brief: bool) -> int:
    ifaces = sh.node.host.ifaces
    if verb in ("add", "del", "delete", "replace", "flush"):
        iface = ifaces.get(args[args.index("dev") + 1]) if "dev" in args else None
        if iface is None:
            io.err("Cannot find that device\n")
            return 1
        if verb == "flush":
            iface.addresses.clear()
            return 0
        address = IPv4Interface(args[0])
        there = address in iface.addresses
        if verb == "add" and there:
            io.err("RTNETLINK answers: File exists\n")
            return 2
        if verb.startswith("del") and not there:
            io.err("RTNETLINK answers: Cannot assign requested address\n")
            return 2
        if verb.startswith("del"):
            iface.addresses.remove(address)
        elif not there:
            iface.addresses.append(address)
        return 0
    name = _named([verb, *args])
    if name and name != "lo" and name not in ifaces:
        io.err(f'Device "{name}" does not exist.\n')
        return 1
    if name in (None, "lo"):
        if brief:
            io.out(f"{'lo':<16} {'UNKNOWN':<14} 127.0.0.1/8 \n")
        else:
            io.out("1: lo: <LOOPBACK,UP,LOWER_UP> mtu 65536 qdisc noqueue state UNKNOWN\n")
            io.out("    inet 127.0.0.1/8 scope host lo\n")
    for i, iface in enumerate(ifaces.values(), start=2):
        if name not in (None, iface.name):
            continue
        state = "UP" if iface.up else "DOWN"
        if brief:
            addresses = "".join(f"{a} " for a in iface.addresses)
            io.out(f"{_at(iface):<16} {state:<14} {addresses}\n")
            continue
        io.out(_link_line(i, iface, state))
        for a in iface.addresses:
            io.out(f"    inet {a} brd {a.network.broadcast_address} scope global {iface.name}\n")
    return 0


def _at(iface) -> str:
    return (
        iface.name if iface.segment is None else f"{iface.name}@if{abs(hash(iface.mac)) % 90 + 10}"
    )


def _link_line(i: int, iface, state: str) -> str:
    flags = "BROADCAST,MULTICAST,UP,LOWER_UP" if iface.up else "BROADCAST,MULTICAST"
    master = f" master {iface.bridge}" if iface.bridge else ""
    return (
        f"{i}: {_at(iface)}: <{flags}> mtu 1500 qdisc noqueue{master} state {state}\n"
        f"    link/ether {iface.mac} brd ff:ff:ff:ff:ff:ff\n"
    )


def _ip_link(sh: Shell, verb: str, args: list[str], io: Streams, brief: bool) -> int:
    ifaces = sh.node.host.ifaces
    if verb == "set":
        iface = ifaces.get(_named(args) or "")
        if iface is None:
            io.err("Cannot find that device\n")
            return 1
        if "up" in args or "down" in args:
            iface.up = "up" in args
            return 0
        return refused(io, "ip link set", " ".join(args[1:]) or "nothing")
    name = _named([verb, *args])
    if name and name not in ifaces:
        io.err(f'Device "{name}" does not exist.\n')
        return 1
    for i, iface in enumerate(ifaces.values(), start=2):
        if name in (None, iface.name):
            state = "UP" if iface.up else "DOWN"
            line = f"{_at(iface):<16} {state:<14} {iface.mac}\n" if brief else ""
            io.out(line or _link_line(i, iface, state))
    return 0


def _ip_route(sh: Shell, verb: str, args: list[str], io: Streams) -> int:
    host = sh.node.host
    if verb in ("add", "replace", "change", "del", "delete"):
        to = network(args[0])
        same = [r for r in host.routes if r.to == to]
        if verb.startswith("del"):
            if not same:
                io.err("RTNETLINK answers: No such process\n")
                return 2
            host.routes = [r for r in host.routes if r.to != to]
            return 0
        if "via" not in args:
            return refused(io, "ip route add", "a route without 'via'")
        via = IPv4Address(args[args.index("via") + 1])
        if verb == "add" and same:
            io.err("RTNETLINK answers: File exists\n")
            return 2
        if not any(via in net for net, _, _ in host.connected()):
            io.err("Error: Nexthop has invalid gateway.\n")
            return 2
        host.routes = [r for r in host.routes if r.to != to] + [Route(to, via)]
        return 0
    if verb == "get" and args:
        leg = host.lookup(IPv4Address(args[0]))
        if leg is None:
            io.err("RTNETLINK answers: Network is unreachable\n")
            return 2
        iface, neighbour, mine = leg
        via = "" if str(neighbour) == args[0] else f"via {neighbour} "
        io.out(f"{args[0]} {via}dev {iface.name} src {mine} uid 0\n    cache\n")
        return 0
    if verb not in ("show", "list", "ls"):
        return refused(io, "ip route", verb)
    lines = []
    for route in host.routes:
        leg = next((i for net, i, _ in host.connected() if route.via in net), None)
        if leg is not None:
            to = "default" if route.to.prefixlen == 0 else str(route.to)
            lines.append((route.to.prefixlen > 0, f"{to} via {route.via} dev {leg.name}"))
    for net, iface, mine in host.connected():
        lines.append((True, f"{net} dev {iface.name} proto kernel scope link src {mine}"))
    io.out("".join(f"{text}\n" for _, text in sorted(lines)))
    return 0


def address_of(sh: Shell, name: str) -> IPv4Address | None:
    """An address, or a name from ``/etc/hosts``."""
    try:
        return IPv4Address(name)
    except AddressValueError:
        pass
    for line in sh.node.files.text.get("/etc/hosts", "").splitlines():
        words = line.split("#")[0].split()
        if name in words[1:]:
            return IPv4Address(words[0])
    return None


LOOPBACK = network("127.0.0.0/8")


def there_and_back(sh: Shell, to: IPv4Address) -> tuple[Way, Way | None]:
    if to in LOOPBACK:
        return Way(source=to), Way(source=to)
    return sh.node.net.round_trip(sh.node.plan.id, to)


@program("ping", says="does a device answer? (-c 3 for three times)")
async def _ping(sh: Shell, words: list[str], io: Streams) -> int:
    found, rest, bad = options(words, "nq4", "ciWws")
    if bad or len(rest) != 1:
        return refused(io, "ping", bad or "no address" if not rest or bad else " ".join(rest))
    to = address_of(sh, rest[0])
    if to is None:
        io.err(f"ping: {rest[0]}: Name or service not known\n")
        return 2
    count = int(found["c"]) if str(found.get("c", "")).isdigit() else None
    wait = float(found.get("i", 1))
    if there_and_back(sh, to)[0].problem == "no_route" and not sh.node.host.lookup(to):
        io.err("ping: connect: Network is unreachable\n")
        return 2
    io.out(f"PING {rest[0]} ({to}) 56(84) bytes of data.\n")
    net = sh.node.net
    times: list[float] = []
    sent = 0
    began = time.monotonic()
    with running(sh, words, io):
        while count is None or sent < count:
            sent += 1
            there, back = there_and_back(sh, to)
            net.show(there, frames.ping(there.source, to, sent))
            ttl = 64 - max(len(there.hops) - 1, 0)
            if back is not None and back.ok:
                ms = net.send(there, back)
                if ms is not None:
                    net.show(back, frames.ping(to, there.source, sent, reply=True))
                    times.append(ms)
                    if await io.sleep(ms / 1000):
                        break
                    shown = f"{ms:.3g}" if ms < 1 else f"{ms:.2f}" if ms < 10 else f"{ms:.1f}"
                    io.out(f"64 bytes from {to}: icmp_seq={sent} ttl={ttl} time={shown} ms\n")
            else:
                net.touch(there)
                if said := _unreachable(sh, there):
                    io.out(f"From {said[0]} icmp_seq={sent} {said[1]}\n")
            if count is not None and sent >= count:
                break
            if await io.sleep(wait):
                break
    lost = round(100 * (sent - len(times)) / sent) if sent else 0
    spent = round((time.monotonic() - began) * 1000)
    io.out(f"\n--- {rest[0]} ping statistics ---\n")
    io.out(
        f"{sent} packets transmitted, {len(times)} received, {lost}% packet loss, time {spent}ms\n"
    )
    if times:
        low, mean, high = min(times), sum(times) / len(times), max(times)
        spread = (sum((t - mean) ** 2 for t in times) / len(times)) ** 0.5
        io.out(f"rtt min/avg/max/mdev = {low:.3f}/{mean:.3f}/{high:.3f}/{spread:.3f} ms\n")
    return 0 if times else 1


def _unreachable(sh: Shell, way: Way) -> tuple[IPv4Address, str] | None:
    """Who says so, and what. None: silence (a device that doesn't forward, or no way back)."""
    if way.problem == "no_neighbour":
        what = "Destination Host Unreachable"
    elif way.problem == "no_route":
        what = "Destination Net Unreachable"
    else:
        return None
    if way.where == sh.node.plan.id:
        return (way.source, what) if way.source else None
    at = way.hops[-1][1]
    # A router's word only arrives when it knows the way back.
    return (at, what) if way.source and sh.node.net.way(way.where, way.source).ok else None


@program("traceroute", "tracepath", says="the routers on the way")
async def _traceroute(sh: Shell, words: list[str], io: Streams) -> int:
    found, rest, bad = options(words, "nIT4", "mqw")
    if bad or not rest:
        return refused(io, words[0], bad or "no address")
    to = address_of(sh, rest[0])
    if to is None:
        io.err(f"{rest[0]}: Name or service not known\n")
        return 2
    most = int(found.get("m", 30))
    io.out(f"traceroute to {rest[0]} ({to}), {most} hops max, 60 byte packets\n")
    net = sh.node.net
    there, back = there_and_back(sh, to)
    with running(sh, words, io):
        for n, (host, address) in enumerate(there.hops[:most], start=1):
            part = net.way(sh.node.plan.id, address)
            home = net.way(host, there.source) if there.source else back
            if part.ok and home is not None and home.ok:
                times = [net.send(part, home) for _ in range(3)]
                shown = "  ".join("*" if t is None else f"{t:.3f} ms" for t in times)
                io.out(f"{n:>2}  {address}  {shown}\n")
                pause = sum(t or 50 for t in times) / 1000
            else:
                io.out(f"{n:>2}  * * *\n")
                pause = 1.0
            if await io.sleep(pause):
                return INTERRUPTED
        if not there.ok:
            for n in range(len(there.hops) + 1, min(len(there.hops) + 4, most + 1)):
                io.out(f"{n:>2}  * * *\n")
                if await io.sleep(1):
                    return INTERRUPTED
    return 0


@program("curl", "wget", says="get a web page, e.g. curl http://10.0.2.5:8080/")
async def _curl(sh: Shell, words: list[str], io: Streams) -> int:
    wget = words[0] == "wget"
    seconds = 20.0
    plain: list[str] = []
    i = 0
    while i < len(words):
        if words[i] in ("--max-time", "--connect-timeout", "-m", "-T") and i + 1 < len(words):
            seconds, i = float(words[i + 1]), i + 2
            continue
        plain.append(words[i])
        i += 1
    found, rest, bad = options(plain, "sSfLIvikgq4", "oOw" if not wget else "O")
    if bad or len(rest) != 1:
        return refused(io, words[0], bad or ("no address" if not rest else " ".join(rest)))
    url = urlsplit(rest[0] if "://" in rest[0] else f"http://{rest[0]}")
    quiet = bool(found.get("s") and not found.get("S"))

    def failed(code: int, what: str) -> int:
        if not quiet:
            io.err(f"curl: ({code}) {what}\n" if not wget else f"wget: {what}\n")
        return code

    if url.scheme != "http":
        return failed(1, f"Protocol {url.scheme!r} isn't simulated here")
    name, port = url.hostname or "", url.port or 80
    to = address_of(sh, name)
    if to is None:
        return failed(6, f"Could not resolve host: {name}")
    net = sh.node.net
    with running(sh, words, io):
        there, back = there_and_back(sh, to)
        if back is None or not back.ok:
            net.touch(there)
            said = _unreachable(sh, there) if not there.ok else None
            if said is None and await io.sleep(seconds):
                return INTERRUPTED
            what = "No route to host" if said else f"Connection timed out after {seconds:g} s"
            return failed(7 if said else 28, f"Failed to connect to {name} port {port}: {what}")
        ms = net.send(there, back, there, back) or 200.0
        if await io.sleep(ms / 1000):
            return INTERRUPTED
        server = sh.node if to in LOOPBACK else device(sh, there)
        listens = server.listening(port)
        talk = frames.Talk(there.source, to, port)
        net.show(there, talk.syn())
        if listens is None:
            net.show(back, talk.refused())
            return failed(
                7, f"Failed to connect to {name} port {port} after {ms:.0f} ms: Connection refused"
            )
        status, page = server.page(listens, url.path or "/")
        net.show(back, talk.accepted())
        net.show(
            there, *talk.asks(f"GET {url.path or '/'} HTTP/1.1\r\nHost: {name}:{port}\r\n\r\n")
        )
        net.show(back, *talk.answers(f"HTTP/1.0 {status} OK\r\n\r\n{page}"))
        net.show(there, talk.closes())
    if found.get("f") and status >= 400:
        return failed(22, f"The requested URL returned error: {status}")
    if found.get("I") or found.get("i"):
        io.out(f"HTTP/1.0 {status} {'OK' if status == 200 else 'File not found'}\n")
        io.out(f"Server: SimpleHTTP/0.6\nContent-type: text/html\nContent-Length: {len(page)}\n\n")
    to_file = found.get("o") or (found.get("O") if wget else None)
    if wget and not to_file:
        to_file = posixpath.basename(url.path) or "index.html"
    if to_file and to_file != "-":
        sh.node.files.write(sh.path(str(to_file)), page)
    elif not found.get("I"):
        io.out(page)
    return 0


def device(sh: Shell, way: Way):
    """The device a way ends at."""
    return sh.node.peers[way.hops[-1][0] if way.hops else sh.node.plan.id]


@program("python3", "python", says="only its web server: python3 -m http.server 8080")
async def _python(sh: Shell, words: list[str], io: Streams) -> int:
    if words[1:3] != ["-m", "http.server"]:
        io.err("python3: only 'python3 -m http.server <port>' is simulated here\n")
        return 1
    rest = words[3:]
    folder = sh.cwd
    if "-d" in rest or "--directory" in rest:
        at = rest.index("-d" if "-d" in rest else "--directory")
        folder = sh.path(rest[at + 1])
        rest = rest[:at] + rest[at + 2 :]
    port = int(rest[0]) if rest and rest[0].isdigit() else 8000
    if sh.node.listening(port):
        io.err("OSError: [Errno 98] Address already in use\n")
        return 1
    with running(sh, words, io) as proc:
        _serve(proc, port, folder)
        io.out(f"Serving HTTP on 0.0.0.0 port {port} (http://0.0.0.0:{port}/) ...\n")
        await io.stop.wait()
    io.out("\nKeyboard interrupt received, exiting.\n")
    return INTERRUPTED


def _serve(proc: Proc, port: int, folder: str) -> None:
    proc.port, proc.folder = port, folder
