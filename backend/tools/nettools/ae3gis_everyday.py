#!/usr/bin/env python3
"""AE3GIS everyday traffic: people browsing, names being looked up, PLCs polled.

One process plays every sender of a run, so a hundred senders cost one small
Python process rather than a hundred. It opens each socket inside the sending
node's network namespace (``setns`` around ``socket()``: a socket stays in the
namespace it was made in), so requests leave from the node's own addresses and
follow the lab's routes, whatever image the node runs. It is only ever a
client: it talks to whatever service really listens on the receiving node.

The netns driver starts it as one of its processes (``ae3gis-netns``, which
stops it with SIGINT) and passes its output on. The spec is the ``everyday``
part of the driver's own spec file (``--spec``)::

    {"duration_s": null, "names": [["web-1", "10.0.1.5"]],
     "flows": [{"id": "e1.1", "pid": 1234, "address": "10.0.1.5", "port": 80,
                "service": "web", "every_s": 15, "seed": "1:h1:web-1:web"}]}

A flow is one sender and one receiver. When it acts comes from one random
generator and what it asks for from another, both seeded by ``seed``, so a run
repeats the same moments even where a server answers differently.

- ``web``: page views, ``every_s`` apart on average, the gaps heavy-tailed
  (Pareto): mostly short, now and then long. A view fetches a page and the
  images, styles and scripts it names, over one connection. Pages are the ones
  the site links to, the first ones most often (Zipf). Only links to plain
  ``.html`` pages are followed, never a query or a path such as ``/stop_plc``
  that may do something. What was fetched before may be asked for again with its date,
  as a browser's cache does, and come back as an empty 304.
- ``dns``: lookups at random moments (exponential gaps), of the lab's own
  names, a few of them often (Zipf); mostly addresses, some reverse lookups.
- ``modbus``: a master polling: one connection kept open, the same few read
  requests every ``every_s`` with a little jitter, sometimes one more. It only
  ever reads (function codes 1 to 4).

A receiver that does not answer is asked again after 5 s, then ever later (at
most 60 s), and picked up when it does.

Prints one JSON object per line: ``req`` {f, t, what, ok, ms, bytes, note} or,
unanswered, {…, ok: false, why: refused | timeout | unreachable | closed |
other}; ``conn`` {f, n, proto, src: [ip, port], dst: [ip, port], start} when a
connection opens (a refused one too: its packets were sent) and ``closed``
{f, n, end}.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import errno
import json
import os
import random
import re
import signal
import socket
import struct
import sys
import time
from urllib.parse import urljoin, urlsplit

PROC = "/proc"
TIMEOUT_S = 5.0
FIRST_S = 3.0  # every sender's first request comes within this
RETRY_S = (5.0, 60.0)  # after a failure: first and longest wait
MAX_BODY = 256 * 1024  # read of one file; the rest is left (no lab-filling downloads)
MAX_PAGES = 40
MAX_PARTS = 8  # images, styles, scripts of one page view

BROWSERS = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) "
    "Version/18.1 Safari/605.1.15",
    "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0",
)
PAGE = re.compile(r"\.html?$", re.I)
PATH = re.compile(r"/[!-~]*")
PART = re.compile(r"\.(?:css|js|png|jpe?g|gif|svg|ico|webp|woff2?)$", re.I)
LINK = re.compile(
    rb"""<\s*(a|link|img|script)\b[^>]*?\b(?:href|src)\s*=\s*["']?([^"'<>\s]+)""", re.I
)


def emit(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, separators=(",", ":")) + "\n")
    sys.stdout.flush()


class NoAnswer(Exception):
    """The receiver did not answer; ``why`` is one of the reasons above."""

    def __init__(self, why: str) -> None:
        super().__init__(why)
        self.why = why


def why(exc: BaseException) -> str:
    if isinstance(exc, NoAnswer):
        return exc.why
    if isinstance(exc, TimeoutError):  # ETIMEDOUT too
        return "timeout"
    if isinstance(exc, ConnectionRefusedError):
        return "refused"
    if isinstance(exc, (ConnectionError, asyncio.IncompleteReadError)):
        return "closed"
    if isinstance(exc, OSError) and exc.errno in (
        errno.EHOSTUNREACH,
        errno.ENETUNREACH,
        errno.EADDRNOTAVAIL,
    ):
        return "unreachable"
    return "other"


# ── sockets in a node's namespace ────────────────────────────────────────


class Namespaces:
    """Opens sockets in nodes' network namespaces, from this one process."""

    def __init__(self) -> None:
        self._home = os.open(f"{PROC}/self/ns/net", os.O_RDONLY)
        self._fds: dict[int, int] = {}

    def socket(self, pid: int, kind: int, family: int = socket.AF_INET) -> socket.socket:
        fd = self._fds.get(pid)
        if fd is None:
            fd = self._fds[pid] = os.open(f"{PROC}/{pid}/ns/net", os.O_RDONLY)
        # No await in between: nothing else of this process runs meanwhile.
        os.setns(fd, os.CLONE_NEWNET)
        try:
            return socket.socket(family, kind)
        finally:
            os.setns(self._home, os.CLONE_NEWNET)


async def writable(loop: asyncio.AbstractEventLoop, sock: socket.socket) -> None:
    """Until a connection that was started is open, or has failed."""
    ready = asyncio.Event()
    loop.add_writer(sock, ready.set)
    try:
        await ready.wait()
    finally:
        loop.remove_writer(sock)


class Connection:
    """A connected socket, reported when it opens and when it closes."""

    count = 0

    def __init__(self, flow: dict, sock: socket.socket, proto: str) -> None:
        Connection.count += 1
        self.n = Connection.count
        self.flow = flow["id"]
        self.sock = sock
        self.proto = proto
        self.target = (flow["address"], int(flow["port"]))
        self.reader: asyncio.StreamReader | None = None
        self.writer: asyncio.StreamWriter | None = None

    async def open(self) -> Connection:
        loop = asyncio.get_running_loop()
        self.sock.setblocking(False)
        start = time.time()
        # Started by hand, to read the port before an answer (a refusal clears it),
        # and finished by hand: a second connect() is an error on some systems.
        code = self.sock.connect_ex(self.target)
        with contextlib.suppress(OSError):
            src = self.sock.getsockname()
            if src[1]:
                emit(
                    {
                        "e": "conn",
                        "f": self.flow,
                        "n": self.n,
                        "proto": self.proto,
                        "src": list(src[:2]),
                        "dst": list(self.target),
                        "start": round(start, 6),
                    }
                )
        try:
            async with asyncio.timeout(TIMEOUT_S):
                if code == errno.EINPROGRESS:
                    await writable(loop, self.sock)
                    code = self.sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
                if code:
                    raise OSError(code, os.strerror(code))
                if self.proto == "tcp":
                    self.reader, self.writer = await asyncio.open_connection(sock=self.sock)
        except BaseException:
            self.close()
            raise
        return self

    def close(self) -> None:
        if self.writer is not None:
            self.writer.close()
        else:
            self.sock.close()
        emit({"e": "closed", "f": self.flow, "n": self.n, "end": round(time.time(), 6)})


class Client:
    """What a flow's sender does; one ``act`` at a time."""

    proto = "tcp"

    def __init__(self, flow: dict, spaces: Namespaces, names: list) -> None:
        self.flow = flow
        self.spaces = spaces
        self.names = names
        self.mean = float(flow["every_s"])
        self.when = random.Random(f"{flow['seed']}:when")
        self.what = random.Random(f"{flow['seed']}:what")

    async def connect(self) -> Connection:
        kind = socket.SOCK_STREAM if self.proto == "tcp" else socket.SOCK_DGRAM
        family = socket.AF_INET6 if ":" in self.flow["address"] else socket.AF_INET
        sock = self.spaces.socket(int(self.flow["pid"]), kind, family)
        return await Connection(self.flow, sock, self.proto).open()

    def pick(self, items: list):
        """One of ``items``, the first most often (Zipf: rank r at 1/r)."""
        return self.what.choices(items, [1 / r for r in range(1, len(items) + 1)])[0]

    async def timed(self, what: str, doing) -> object:
        """Await ``doing`` (→ result, bytes, note), reported as one request."""
        t, t0 = time.time(), time.monotonic()
        row = {"e": "req", "f": self.flow["id"], "t": round(t, 6), "what": what}
        try:
            async with asyncio.timeout(TIMEOUT_S * 2):
                result, size, note = await doing
        except (OSError, EOFError, ValueError, asyncio.LimitOverrunError, NoAnswer) as exc:
            emit({**row, "ok": False, "why": why(exc)})
            raise NoAnswer(why(exc)) from exc
        ms = round((time.monotonic() - t0) * 1000, 2)
        emit({**row, "ok": True, "ms": ms, "bytes": size, "note": note})
        return result

    def gap(self) -> float:
        raise NotImplementedError

    async def act(self) -> None:
        raise NotImplementedError

    def close(self) -> None:
        pass


# ── web ──────────────────────────────────────────────────────────────────


def links(body: bytes, base: str) -> tuple[list[str], list[str]]:
    """(pages, parts) a page names on its own site, as paths: ``<a>`` links to
    plain pages, and its images, styles and scripts. No queries: a link that
    does something must never be followed."""
    pages: dict[str, None] = {}
    parts: dict[str, None] = {}
    site = urlsplit(base)
    for tag, raw in LINK.findall(body):
        with contextlib.suppress(ValueError):
            url = urlsplit(urljoin(base, raw.decode("latin-1").strip()))
            if (url.scheme, url.netloc) != (site.scheme, site.netloc) or url.query:
                continue
            if not PATH.fullmatch(url.path):
                continue
            if tag.lower() == b"a":
                if PAGE.search(url.path):
                    pages[url.path] = None
            elif PART.search(url.path):
                parts[url.path] = None
    return list(pages), list(parts)


class Web(Client):
    def __init__(self, *args) -> None:
        super().__init__(*args)
        address, port = self.flow["address"], int(self.flow["port"])
        host = f"[{address}]" if ":" in address else address
        self.host = host if port == 80 else f"{host}:{port}"
        self.agent = self.what.choice(BROWSERS)
        self.pages = ["/"]
        self.parts: dict[str, list[str]] = {}  # page -> what it names
        self.cache: dict[str, str] = {}  # path -> the header asking if it changed
        self.conn: Connection | None = None

    def gap(self) -> float:
        # Pareto, shape 1.5: its mean is three times its smallest value.
        return min(self.mean / 3 * self.when.paretovariate(1.5), 10 * self.mean)

    async def act(self) -> None:
        page = self.pick(self.pages)
        try:
            await self.fetch(page)
            for part in self.parts.get(page, []):
                await self.fetch(part)
        finally:
            self.close()

    def close(self) -> None:
        if self.conn is not None:
            self.conn.close()
            self.conn = None

    async def fetch(self, path: str) -> None:
        condition = self.cache.get(path) if self.what.random() < 0.5 else None
        status, head, body = await self.timed(f"GET {path}", self._get(path, condition))
        if status == 200:
            for name, ask in ((b"etag", "If-None-Match"), (b"last-modified", "If-Modified-Since")):
                if name in head:
                    self.cache[path] = f"{ask}: {head[name].decode('latin-1')}"
                    break
            if b"html" in head.get(b"content-type", b"").lower():
                pages, parts = links(body, f"http://{self.host}{path}")
                self.parts[path] = parts[:MAX_PARTS]
                self.pages = list(dict.fromkeys([*self.pages, *pages]))[:MAX_PAGES]
        elif status in (301, 302, 303, 307, 308) and path == "/":
            # The site's front page is elsewhere on it (never followed further).
            with contextlib.suppress(ValueError):
                where = head.get(b"location", b"").decode("latin-1")
                to = urlsplit(urljoin(f"http://{self.host}/", where))
                if to.netloc == self.host and not to.query and PATH.fullmatch(to.path):
                    self.pages = list(dict.fromkeys([*self.pages, to.path]))

    async def _get(self, path: str, condition: str | None) -> tuple:
        reused = self.conn is not None
        if self.conn is None:
            self.conn = await self.connect()
        lines = [
            f"GET {path} HTTP/1.1",
            f"Host: {self.host}",
            f"User-Agent: {self.agent}",
            "Accept: text/html,application/xhtml+xml,image/avif,image/webp,*/*;q=0.8",
            "Accept-Language: en-US,en;q=0.5",
            "Connection: keep-alive",
            *([condition] if condition else []),
        ]
        try:
            self.conn.writer.write(("\r\n".join(lines) + "\r\n\r\n").encode())
            status, head, body, size, more = await read_response(self.conn.reader)
        except (ConnectionError, asyncio.IncompleteReadError):
            self.close()
            if reused:  # the server had closed the idle connection
                return await self._get(path, condition)
            raise
        if not more:
            self.close()
        return (status, head, body), size, str(status)


async def read_response(reader: asyncio.StreamReader) -> tuple[int, dict, bytes, int, bool]:
    """(status, headers, body up to ``MAX_BODY``, bytes read, whether the
    connection can take another request)."""
    try:
        raw = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), TIMEOUT_S)
    except asyncio.IncompleteReadError as exc:
        if exc.partial and not exc.partial.startswith(b"HTTP/"):
            raise NoAnswer("other") from None
        raise
    except asyncio.LimitOverrunError:
        raise NoAnswer("other") from None
    first, *rest = raw.split(b"\r\n")
    m = re.match(rb"HTTP/1\.(\d) (\d{3})", first)
    if m is None:
        raise NoAnswer("other")
    head = {}
    for line in rest:
        name, sep, value = line.partition(b":")
        if sep:
            head[name.strip().lower()] = value.strip()
    status = int(m[2])
    close = m[1] == b"0" or b"close" in head.get(b"connection", b"").lower()
    body = b""
    if status in (204, 304) or status < 200:
        pass
    elif b"chunked" in head.get(b"transfer-encoding", b"").lower():
        while True:
            size = int((await reader.readuntil(b"\n")).split(b";")[0].strip() or b"0", 16)
            if len(body) + size > MAX_BODY:
                close = True
                break
            body += (await reader.readexactly(size + 2))[:size]
            if not size:
                break
    elif head.get(b"content-length", b"").isdigit():
        length = int(head[b"content-length"])
        body = await reader.readexactly(min(length, MAX_BODY))
        close = close or length > MAX_BODY
    else:
        close = True
        while len(body) < MAX_BODY and (more := await reader.read(65536)):
            body += more
    return status, head, body, len(raw) + len(body), not close


# ── dns ──────────────────────────────────────────────────────────────────

QTYPES = {"A": 1, "AAAA": 28, "PTR": 12}
RCODES = {0: "found", 2: "server failure", 3: "no such name", 5: "refused"}


def dns_query(ident: int, name: str, qtype: str) -> bytes:
    labels = b"".join(bytes([len(p)]) + p.encode("ascii") for p in name.split(".") if p)
    return (
        struct.pack(">6H", ident, 0x0100, 1, 0, 0, 0)
        + labels
        + b"\0"
        + struct.pack(">2H", QTYPES[qtype], 1)
    )


class Dns(Client):
    proto = "udp"

    def __init__(self, *args) -> None:
        super().__init__(*args)
        # Each sender has its own favourites.
        self.hosts = [h for h in self.names if h[0]] or [["localhost", "127.0.0.1"]]
        self.what.shuffle(self.hosts)

    def gap(self) -> float:
        return min(self.when.expovariate(1 / self.mean), 10 * self.mean)

    async def act(self) -> None:
        name, ip = self.pick(self.hosts)
        kind = self.what.choices(["A", "AAAA", "PTR"], [75, 10, 15])[0]
        if kind == "PTR" and re.fullmatch(r"\d+(\.\d+){3}", ip or ""):
            name = ".".join(reversed(ip.split("."))) + ".in-addr.arpa"
        elif kind == "PTR":
            kind = "A"
        await self.timed(f"{kind} {name}", self._ask(name, kind))

    async def _ask(self, name: str, kind: str) -> tuple:
        loop = asyncio.get_running_loop()
        ident = self.what.randrange(1 << 16)
        conn = await self.connect()
        try:
            await loop.sock_sendall(conn.sock, dns_query(ident, name, kind))
            async with asyncio.timeout(TIMEOUT_S):
                while True:
                    answer = await loop.sock_recv(conn.sock, 4096)
                    if len(answer) >= 12 and answer[:2] == struct.pack(">H", ident):
                        break
        finally:
            conn.close()
        code = answer[3] & 0x0F
        return None, len(answer), RCODES.get(code, f"code {code}")


# ── modbus ───────────────────────────────────────────────────────────────

# Read function codes only: writing could change the process a lab simulates.
READS = {1: "coils", 2: "discrete inputs", 3: "holding registers", 4: "input registers"}


class Modbus(Client):
    def __init__(self, *args) -> None:
        super().__init__(*args)
        self.conn: Connection | None = None
        self.tid = 0
        # What this master polls, fixed for the run (low addresses, which
        # small PLCs have); a block the PLC refuses is dropped.
        self.blocks = [self.block() for _ in range(self.what.randint(2, 4))]

    def block(self) -> tuple[int, int, int]:
        code = self.what.choice((3, 3, 4, 1, 2))
        most = 16 if code in (3, 4) else 64
        return code, self.what.randrange(0, 33, 8), self.what.randint(1, most)

    def gap(self) -> float:
        return self.mean * min(max(self.when.gauss(1, 0.05), 0.8), 1.2)

    async def act(self) -> None:
        extra = [self.block()] if self.what.random() < 0.1 else []
        for block in [*self.blocks, *extra]:
            code, start, count = block
            what = f"read {count} {READS[code]} at {start}"
            try:
                refused = await self.timed(what, self._read(*block))
            except NoAnswer:
                self.close()
                raise
            if refused and block in self.blocks:
                self.blocks = [b for b in self.blocks if b != block] or [(3, 0, 1)]

    def close(self) -> None:
        if self.conn is not None:
            self.conn.close()
            self.conn = None

    async def _read(self, code: int, start: int, count: int) -> tuple:
        reused = self.conn is not None
        if self.conn is None:
            self.conn = await self.connect()
        self.tid = (self.tid + 1) % 65536
        reader = self.conn.reader
        try:
            self.conn.writer.write(struct.pack(">3H2B2H", self.tid, 0, 6, 1, code, start, count))
            async with asyncio.timeout(TIMEOUT_S):
                while True:
                    tid, proto, length = struct.unpack(">3H", await reader.readexactly(6))
                    if proto != 0 or not 3 <= length <= 254:
                        raise NoAnswer("other")
                    pdu = (await reader.readexactly(length))[1:]
                    if tid == self.tid:
                        break
        except (ConnectionError, asyncio.IncompleteReadError):
            self.close()
            if reused:  # the PLC had closed the idle connection
                return await self._read(code, start, count)
            raise
        refused = bool(pdu[0] & 0x80)
        return refused, 6 + length, f"exception {pdu[1]}" if refused else "ok"


# ── running ──────────────────────────────────────────────────────────────

SERVICES = {"web": Web, "dns": Dns, "modbus": Modbus}


async def play(client: Client) -> None:
    """Act, wait, act… until cancelled. Moments are planned from the start of
    the run, so a slow answer does not push later ones back."""
    now = asyncio.get_running_loop().time
    due = now() + client.when.uniform(0, min(client.mean, FIRST_S))
    failed = 0
    try:
        while True:
            await asyncio.sleep(max(due - now(), 0))
            try:
                await client.act()
                failed = 0
            except NoAnswer:
                failed += 1
            due = max(due + client.gap(), now())
            if failed:
                due = max(due, now() + min(RETRY_S[0] * 2 ** (failed - 1), RETRY_S[1]))
    finally:
        client.close()


async def run(spec: dict, stop: asyncio.Event) -> int:
    spaces = Namespaces()
    names = spec.get("names") or []
    tasks = [
        asyncio.ensure_future(play(SERVICES[f["service"]](f, spaces, names)))
        for f in spec.get("flows", [])
    ]
    stopper = asyncio.ensure_future(stop.wait())
    # A sender never ends by itself: one that does has failed.
    done, _ = await asyncio.wait(
        [stopper, *tasks],
        timeout=spec.get("duration_s") or None,
        return_when=asyncio.FIRST_COMPLETED,
    )
    for t in (stopper, *tasks):
        t.cancel()
    results = await asyncio.gather(*tasks, return_exceptions=True)
    broken = [r for r in results if isinstance(r, Exception)]
    if broken and done - {stopper}:
        raise broken[0]
    return 0


async def amain(args) -> int:
    with open(args.spec) as fh:
        spec = json.load(fh)["everyday"]
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    return await run(spec, stop)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--spec", default="/ae3gis/spec.json")
    try:
        return asyncio.run(amain(ap.parse_args(argv)))
    except Exception as exc:  # one line: the run shows it
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
