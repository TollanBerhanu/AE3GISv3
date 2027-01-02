"""Terminals outlive the browser that shows them: who gets which shell, and how each ends."""

from __future__ import annotations

import asyncio
import json
from functools import partial
from itertools import count

import pytest
from starlette.websockets import WebSocketDisconnect

from engine.demo.engine import DemoEngine
from engine.terminal import SHELL_OVER
from services import terminals as service
from services.terminals import Key, Terminals

MINE, OTHERS = "m" * 32, "o" * 32
PROMPT = b"\x1b]133;D;0\x07$ "


class FakeShell:
    """Prints what a test tells it to. ``jobs``: what runs in its background."""

    def __init__(self, *printed: bytes, jobs: int = 0) -> None:
        self.printed: asyncio.Queue[bytes] = asyncio.Queue()
        for data in printed:
            self.printed.put_nowait(data)
        self.jobs, self.typed, self.sizes = jobs, b"", []
        self.taken = 0  # bytes read from it
        self.reachable = self.alive = True

    async def read(self) -> bytes:
        data = await self.printed.get()
        self.taken += len(data)
        return data

    def write(self, data: bytes) -> None:
        self.typed += data

    def resize(self, cols: int, rows: int) -> None:
        self.sizes.append((cols, rows))

    async def hang_up(self, *, if_idle: bool = False) -> bool:
        if not self.reachable or (if_idle and self.jobs):
            return False
        self.printed.put_nowait(SHELL_OVER)
        if not self.jobs:
            self.printed.put_nowait(b"")
        return True

    async def close(self) -> None:
        self.alive = False


class Browser:
    """A WebSocket's other end."""

    def __init__(self) -> None:
        self.inbox: asyncio.Queue = asyncio.Queue()
        self.hello: dict | None = None
        self.screen, self.code = b"", None
        self.takes_nothing = False

    async def receive(self):
        return await self.inbox.get()

    async def send_bytes(self, data: bytes) -> None:
        if self.takes_nothing:
            await asyncio.sleep(3600)
        self.screen += data

    async def send_text(self, text: str) -> None:
        self.hello = json.loads(text)

    async def close(self, code: int = 1000, reason: str = "") -> None:
        self.code = code

    def types(self, text: str) -> None:
        self.inbox.put_nowait({"type": "websocket.receive", "text": text})

    def says(self, **message) -> None:
        self.types(json.dumps(message))

    def leaves(self) -> None:
        self.inbox.put_nowait({"type": "websocket.disconnect"})


class Desk:
    """Terminals on fake shells, and the browsers looking at them."""

    def __init__(self) -> None:
        self.terminals, self.shells = Terminals(), []

    async def opens(
        self, shell: FakeShell | None = None, *, user="ann", browser=MINE, node="h1", topology="t"
    ) -> Browser:
        async def start():
            self.shells.append(shell or FakeShell(PROMPT))
            return self.shells[-1]

        ws = Browser()
        key = Key(user, browser, topology, node)
        ws.task = asyncio.create_task(self.terminals.serve(ws, key, start))
        await settled()
        return ws

    def left(self) -> int:
        return len(self.terminals._all)


async def settled() -> None:
    for _ in range(20):
        await asyncio.sleep(0)


def desk(test):
    def play(monkeypatch):
        async def go():
            async with asyncio.timeout(20):
                await test(Desk(), monkeypatch)

        asyncio.run(go())

    play.__name__ = test.__name__
    return play


# ── coming back ──


@desk
async def test_a_reload_finds_the_shell_and_what_it_printed(desk, _):
    a = await desk.opens()
    assert a.hello == {
        "type": "shell",
        "resumed": False,
        "markers": False,
        "busy": False,
        "exit": None,
    }
    a.types("make\r")
    await settled()
    a.leaves()
    await a.task
    desk.shells[0].printed.put_nowait(b"make\r\n\x1b]133;C\x07building\r\n")
    await settled()
    b = await desk.opens()
    assert len(desk.shells) == 1 and desk.shells[0].typed == b"make\r"
    assert b.hello["resumed"] and b.hello["busy"]
    assert b.screen == PROMPT + b"make\r\n\x1b]133;C\x07building\r\n"
    desk.shells[0].printed.put_nowait(b"done\r\n")
    await settled()
    assert b.screen.endswith(b"building\r\ndone\r\n")


@desk
async def test_a_second_tab_takes_it_over(desk, _):
    a = await desk.opens()
    b = await desk.opens()
    await a.task
    assert (a.code, b.code) == (service.TAKEN_OVER, None)
    a.types("from the first\r")
    b.types("from the second\r")
    desk.shells[0].printed.put_nowait(b"hi")
    await settled()
    assert desk.shells[0].typed == b"from the second\r"
    assert b"hi" in b.screen and b"hi" not in a.screen
    # Two at once: one shell, and the last one has it.
    both = await asyncio.gather(desk.opens(node="h2"), desk.opens(node="h2"))
    await settled()
    assert sorted(str(x.code) for x in both) == ["4009", "None"] and len(desk.shells) == 2


@desk
async def test_a_browser_that_hangs_is_replaced_at_once(desk, monkeypatch):
    a = await desk.opens()
    a.takes_nothing = True
    desk.shells[0].printed.put_nowait(b"never arrives")
    await settled()
    b = await desk.opens()
    assert b"never arrives" in b.screen
    await a.task
    # And one that hangs while nobody else comes is given up.
    monkeypatch.setattr(service, "PATIENCE_S", 0.01)
    b.takes_nothing = True
    desk.shells[0].printed.put_nowait(b"more")
    await b.task
    assert desk.left() == 1


@desk
async def test_a_shell_is_only_its_own_persons(desk, _):
    await desk.opens(FakeShell(b"a secret"))
    for other in (
        {"user": "bob"},  # also in the same browser, signed in after her
        {"browser": OTHERS},  # somebody else on the demo's shared account
        {"node": "h2"},
        {"topology": "t2"},
        {"browser": None},
    ):
        ws = await desk.opens(**other)
        assert not ws.hello["resumed"] and b"a secret" not in ws.screen
    assert len(desk.shells) == 6
    assert desk.terminals.open_on("ann", MINE, "t") == {"h1": True, "h2": True}
    assert desk.terminals.open_on("bob", OTHERS, "t") == {}


def test_only_an_id_nobody_can_guess_counts():
    assert service.browser_id(MINE) == MINE
    for bad in (None, "", "1", "a" * 21, "a" * 65, "a b" * 10):
        assert service.browser_id(bad) is None


@desk
async def test_an_editor_is_told_to_draw_its_screen_again(desk, monkeypatch):
    monkeypatch.setattr(service, "REDRAW_S", 0)
    a = await desk.opens(FakeShell(b"\x1b[?1049h\x1b[2Jtext"))
    a.says(type="resize", cols=100, rows=30)
    await settled()
    assert desk.shells[0].sizes == [(100, 30)]
    b = await desk.opens()
    b.says(type="resize", cols=100, rows=30)
    await settled()
    assert desk.shells[0].sizes[1:] == [(100, 29), (100, 30)]


# ── how it ends ──


@desk
async def test_closing_the_terminal_ends_its_shell(desk, _):
    a = await desk.opens()
    a.says(type="end")
    await a.task
    await settled()
    assert desk.left() == 0 and not desk.shells[0].alive
    assert not (await desk.opens()).hello["resumed"]


@desk
async def test_what_runs_in_the_background_keeps_a_terminal_that_is_read(desk, _):
    a = await desk.opens(FakeShell(PROMPT, jobs=1))
    a.says(type="end")
    await a.task
    await settled()
    server = desk.shells[0]
    assert server.alive and desk.terminals.open_on("ann", MINE, "t") == {}
    server.printed.put_nowait(b'"GET / HTTP/1.1" 200')
    await settled()
    assert server.printed.empty()
    b = await desk.opens()  # a new shell, whatever the old one left
    assert not b.hello["resumed"]
    server.printed.put_nowait(b"")  # the server ended
    await settled()
    assert not server.alive and desk.left() == 1


@desk
async def test_exit_ends_it_too(desk, _):
    a = await desk.opens(FakeShell(PROMPT, jobs=1))
    desk.shells[0].printed.put_nowait(b"logout\r\n" + SHELL_OVER)
    await a.task
    assert a.code == service.SHELL_ENDED and a.screen.endswith(b"logout\r\n" + SHELL_OVER)


@desk
async def test_one_that_cannot_be_reached_is_ended_later(desk, monkeypatch):
    """Its container is paused: the class is."""
    monkeypatch.setattr(service, "RETRY_S", 0.01)
    a = await desk.opens()
    desk.shells[0].reachable = False
    a.says(type="end")
    await a.task
    await asyncio.sleep(0.05)
    assert desk.shells[0].alive
    desk.shells[0].reachable = True
    await asyncio.sleep(0.05)
    assert desk.left() == 0


@desk
async def test_one_left_alone_ends_unless_something_runs_in_it(desk, monkeypatch):
    monkeypatch.setattr(service, "LEFT_ALONE_S", 0.05)
    monkeypatch.setattr(service, "LOOK_AGAIN_S", 0.05)
    idle, busy, seen = [await desk.opens(node=n) for n in ("idle", "busy", "seen")]
    desk.shells[1].jobs = 1
    for ws in (idle, busy, seen):
        ws.leaves()
    await settled()
    seen = await desk.opens(node="seen")
    await asyncio.sleep(0.2)
    assert desk.terminals.open_on("ann", MINE, "t") == {"busy": False, "seen": True}
    desk.shells[1].jobs = 0
    await asyncio.sleep(0.1)
    assert desk.terminals.open_on("ann", MINE, "t") == {"seen": True}


@desk
async def test_without_an_id_to_come_back_with_it_ends_at_once(desk, _):
    a = await desk.opens(browser=None)
    a.leaves()
    await a.task
    await settled()
    assert desk.left() == 0


@desk
async def test_a_person_has_so_many(desk, monkeypatch):
    monkeypatch.setattr(service, "MAX_PER_PERSON", 3)
    first, second, _ = [await desk.opens(node=n) for n in ("1", "2", "3")]
    full = await desk.opens(node="4")
    with pytest.raises(service.TooManyShells):
        await full.task
    assert (await desk.opens(user="bob")).hello  # that is only ann's
    # One nobody looks at makes room, the one left longest first, if it does nothing.
    desk.shells[0].jobs = 1
    for ws in (first, second):
        ws.leaves()
        await ws.task
    assert (await desk.opens(node="4")).hello
    assert list(desk.terminals.open_on("ann", MINE, "t")) == ["1", "3", "4"]


@desk
async def test_all_end_with_the_lab_and_with_the_backend(desk, _):
    a = await desk.opens()
    b = await desk.opens(topology="t2")
    desk.terminals.lab_gone("t")
    await a.task
    assert (a.code, b.code) == (service.SHELL_ENDED, None)
    await desk.terminals.shutdown()
    assert desk.left() == 0 and not any(s.alive for s in desk.shells)
    await b.task
    assert {t for t in asyncio.all_tasks() if t.get_name().startswith("terminal")} == set()


@desk
async def test_a_flood_nobody_sees_is_read_slowly(desk, monkeypatch):
    monkeypatch.setattr(service, "BURST", 10_000)
    monkeypatch.setattr(service, "SLOW_BYTES_S", 10_000)
    a = await desk.opens()
    shell = desk.shells[0]
    for _ in range(1000):
        shell.printed.put_nowait(b"y\n" * 500)
    while shell.taken < 500_000:
        await asyncio.sleep(0)
    a.leaves()
    await a.task
    before = shell.taken
    await asyncio.sleep(0.5)
    assert shell.taken - before < 20_000
    b = await desk.opens()  # whoever comes back waits for nothing
    while shell.taken < 900_000:
        await asyncio.sleep(0)
    b.leaves()


# ── through the app ──


@pytest.fixture
def fake_engine() -> DemoEngine:
    engine = DemoEngine()
    engine.start_s = 0
    return engine


class Typing:
    def __init__(self, ws) -> None:
        self.ws, self.hello, self.screen = ws, None, ""
        while self.hello is None:
            text = ws.receive_text()
            self.hello = json.loads(text) if text.startswith("{") else None

    def until(self, end: str) -> str:
        while end not in self.screen:
            self.screen += self.ws.receive_bytes().decode()
        at = self.screen.index(end) + len(end)
        shown, self.screen = self.screen[:at], self.screen[at:]
        return shown

    def type(self, text: str) -> None:
        self.ws.send_text(text)


def exec_path(tid: str, headers: dict, browser: str = MINE, node: str = "hB") -> str:
    token = headers["Authorization"].split()[1]
    return f"/api/v1/topologies/ws/{tid}/exec/{node}?token={token}&browser={browser}"


def test_a_class_comes_back_to_its_terminals(classroom):
    """The web server of an exercise, started in the background, through a reload and
    after its terminal was closed."""
    client, alice = classroom.client, classroom.student("alice")
    tid = classroom.create(alice)["id"]
    client.post(f"/api/v1/topologies/{tid}/deploy", headers=alice)
    classroom.wait()
    connect = partial(client.websocket_connect, exec_path(tid, alice))

    def terminals(headers, browser=MINE):
        url = f"/api/v1/topologies/{tid}/terminals?browser={browser}"
        return client.get(url, headers=headers).json()

    asked = count(1)

    def answers() -> bool:
        with client.websocket_connect(exec_path(tid, alice, node="hA")) as ws:
            t, n = Typing(ws), next(asked)
            t.type(f'curl -s http://10.0.2.5:8080/; echo {n}-"got" $?\r')
            t.until(f"{n}-got ")
            return t.until("\r\n") == "0\r\n"

    with connect() as ws:
        t = Typing(ws)
        t.until("# ")
        t.type("python3 -m http.server 8080 &\r")
        t.until("Serving HTTP")
    assert answers()
    assert terminals(alice) == [
        {"node_id": "hB", "shown": False},
        {"node_id": "hA", "shown": False},
    ]
    assert terminals(alice, OTHERS) == []
    assert terminals(classroom.admin) == []  # may open it, but hers are hers

    with client.websocket_connect(exec_path(tid, classroom.admin)) as ws:
        assert not Typing(ws).hello["resumed"]
    with connect() as ws:
        t = Typing(ws)
        assert t.hello["resumed"] and "Serving HTTP" in t.until("Serving HTTP")
        t.type(json.dumps({"type": "end"}))
        with pytest.raises(WebSocketDisconnect) as closed:
            while True:
                ws.receive_bytes()
        assert closed.value.code == service.SHELL_ENDED
    assert [t["node_id"] for t in terminals(alice)] == ["hA"]
    assert answers()

    client.post(f"/api/v1/topologies/{tid}/destroy", headers=alice)
    classroom.wait()
    assert terminals(alice) == [] and not classroom.app.state.terminals._all
