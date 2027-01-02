"""The terminals people have open: a shell outlives the browser that shows it.

A shell is started for a person in their browser, on one node of one topology
(``Key``), and stays when its WebSocket goes: a page reload, a closed tab or a lost
connection ends nothing. It is read all the while (``Session``), the last part of what it
prints is kept (``domain/scrollback.py``), and whoever comes back with the same key sees
that again. Nobody else can: the key holds who is signed in, and always a random id that
only their browser knows, which tells people apart who share an account or have none.

One browser tab at a time shows a shell; the next one takes it over. Closing the
terminal ends the shell and what runs in the foreground. Programs put in the background
keep their terminal, still read, for as long as they run. The same happens to a shell
nobody came back to for ``LEFT_ALONE_S``, unless there is something in its background.
All of them end with their lab, since the container is gone, and with the backend.

A terminal nobody looks at is read slowly once it has printed a lot: the program that
prints then waits, where a ``yes`` left behind would keep a CPU core busy.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
from collections.abc import Awaitable, Callable
from typing import Any, NamedTuple
from weakref import WeakValueDictionary

from fastapi import WebSocket, WebSocketDisconnect

from domain.scrollback import Scrollback
from engine.base import Shell

log = logging.getLogger(__name__)

LEFT_ALONE_S = 30 * 60.0
# A shell left alone with something in its background: when to look again. And one that
# couldn't be ended (its container is paused): when to try again.
LOOK_AGAIN_S = 5 * 60.0
RETRY_S = 30.0
# Each costs a `docker exec` client (about 25 MB) and a process in the node.
MAX_PER_PERSON = 30
# Nobody looks: this many bytes at once, then so many a second. And what an ended shell
# printed that is still on its way, which would take minutes that slowly.
BURST = 1024 * 1024
SLOW_BYTES_S = 256 * 1024
LAST_BYTES = 16 * 1024 * 1024
# A browser that takes nothing for this long is gone (a laptop asleep).
PATIENCE_S = 15.0
# An editor draws its screen again when the size changes, so it has to see it change.
REDRAW_S = 0.2

# Why a WebSocket is closed, besides ``api/access.py``'s.
SHELL_ENDED = 4000
TOO_MANY = 4008
TAKEN_OVER = 4009
REASONS = {SHELL_ENDED: "The shell ended", TAKEN_OVER: "Open in another tab"}

_BROWSER = re.compile(r"[A-Za-z0-9_-]{22,64}")


class Key(NamedTuple):
    """Whose shell it is, and where."""

    user_id: str | None  # None with accounts off
    browser: str | None  # None: nobody can come back to it
    topology_id: str
    node_id: str

    def same_person(self, other: Key) -> bool:
        if self.user_id or other.user_id:
            return self.user_id == other.user_id
        return self.browser == other.browser


def browser_id(given: str | None) -> str | None:
    """Only one long enough not to be guessed counts."""
    return given if given and _BROWSER.fullmatch(given) else None


class TooManyShells(Exception):
    def __str__(self) -> str:
        return (
            f"You have {MAX_PER_PERSON} terminals open, counting closed ones in which something "
            "still runs. Close some first."
        )


class Viewer:
    """The browser tab that shows a shell."""

    def __init__(self, websocket: WebSocket) -> None:
        self.websocket = websocket
        # How it ends: the code to close it with, or None when it is gone already.
        self.left: asyncio.Future[int | None] = asyncio.get_running_loop().create_future()
        self._patience: asyncio.Timeout | None = None

    def leave(self, code: int | None = None) -> None:
        if self.left.done():
            return
        self.left.set_result(code)
        if self._patience:  # nobody waits for a send that hangs
            self._patience.reschedule(asyncio.get_running_loop().time())

    async def send(self, data: bytes | dict[str, Any]) -> None:
        if self.left.done():
            return
        try:
            async with asyncio.timeout(PATIENCE_S) as patience:
                self._patience = patience
                try:
                    if isinstance(data, bytes):
                        await self.websocket.send_bytes(data)
                    else:
                        await self.websocket.send_text(json.dumps(data))
                finally:
                    self._patience = None
        except Exception:  # it took nothing for too long, or the connection is gone
            self.leave()

    async def listen(self, session: Session) -> None:
        with contextlib.suppress(WebSocketDisconnect, RuntimeError):
            while (msg := await self.websocket.receive())["type"] == "websocket.receive":
                data = msg.get("bytes")
                await session.handle(data if data is not None else (msg.get("text") or "").encode())
        self.leave()


class Session:
    """One shell, read for as long as its terminal is open."""

    def __init__(self, key: Key, shell: Shell, forget: Callable[[Session], None]) -> None:
        self.key, self.shell, self._forget = key, shell, forget
        self.printed = Scrollback()
        self.viewer: Viewer | None = None
        self.left_at = 0.0
        # The shell ended, or was told to: nobody gets it any more. Programs it left
        # behind may still have its terminal.
        self.over = False
        self._loop = asyncio.get_running_loop()
        self._hurry = asyncio.Event()  # stop waiting to read on
        # A viewer gets what was printed before, then the rest, in order.
        self._turn = asyncio.Lock()
        self._to_redraw = False
        self._allowance, self._counted_at = float(BURST), 0.0
        self._ending: asyncio.Task | None = None
        self.reading = asyncio.create_task(self._read(), name=f"terminal:{key.node_id}")

    # ── what it prints ──
    async def _read(self) -> None:
        try:
            while data := await self.shell.read():
                async with self._turn:
                    self.printed.add(data)
                    if self.viewer:
                        await self.viewer.send(data)
                if self.printed.over and not self.over:
                    self._end_with(self._end(after=1.0))  # by itself, usually
                await self._slow_down(len(data))
        except Exception:
            log.exception("Reading a terminal on %s failed", self.key.node_id)
        finally:
            self._is_over()
            self._stop_ending()
            self._forget(self)
            await self.shell.close()

    async def _slow_down(self, printed: int) -> None:
        now = self._loop.time()
        earned = (now - self._counted_at) * SLOW_BYTES_S
        self._counted_at = now
        self._allowance = max(self._allowance, min(self._allowance + earned, BURST)) - printed
        if self.viewer:
            self._allowance = max(self._allowance, 0.0)
        elif self._allowance < 0:
            self._hurry.clear()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._hurry.wait(), -self._allowance / SLOW_BYTES_S)

    # ── who looks at it ──
    async def show(self, viewer: Viewer) -> None:
        """What it printed before, then everything, until ``viewer`` leaves."""
        self._stop_ending()
        self._take_from(self.viewer)
        async with self._turn:
            self._take_from(self.viewer)  # of two that came at once the last has it
            self.viewer = viewer
            self._hurry.set()
            p, before = self.printed, self.printed.replay()
            self._to_redraw = bool(before) and p.other_screen
            await viewer.send(
                {
                    "type": "shell",
                    "resumed": bool(before),
                    "markers": p.markers,
                    "busy": p.busy,
                    "exit": p.exit,
                }
            )
            if before:
                await viewer.send(before)
        if self.over:
            viewer.leave(SHELL_ENDED)

    @staticmethod
    def _take_from(viewer: Viewer | None) -> None:
        if viewer:
            viewer.leave(TAKEN_OVER)

    def leave(self, viewer: Viewer) -> None:
        viewer.leave()
        if self.viewer is not viewer:
            return  # another has it now
        self.viewer = None
        self.left_at = self._loop.time()
        if self.over:
            return
        if self.key.browser is None:
            self.end()
        else:
            self._ending = asyncio.create_task(self._end_left_alone())

    async def handle(self, data: bytes) -> None:
        """What the browser sends: keys, or a message about the terminal."""
        if self.over:
            return
        message = _message(data)
        if message is None:
            self.printed.typed(data)
            self.shell.write(data)
        elif message["type"] == "end":
            self.end()
        else:
            cols, rows = (_size(message.get(k)) for k in ("cols", "rows"))
            if self._to_redraw:
                self._to_redraw = False
                self.shell.resize(cols, rows - 1)
                await asyncio.sleep(REDRAW_S)
            self.shell.resize(cols, rows)

    # ── its end ──
    def end(self) -> None:
        """End the shell. What runs in its background goes on."""
        if not self.over:
            self._end_with(self._end())

    def _end_with(self, ending: Awaitable[None]) -> None:
        self._is_over()
        self._stop_ending()
        self._ending = asyncio.ensure_future(ending)

    def _is_over(self) -> None:
        if not self.over:
            self.over = True
            self._allowance += LAST_BYTES
            self._hurry.set()
        if self.viewer:
            self.viewer.leave(SHELL_ENDED)

    async def _end(self, after: float = 0.0) -> None:
        await asyncio.sleep(after)
        while not await self.shell.hang_up():
            await asyncio.sleep(RETRY_S)

    async def _end_left_alone(self) -> None:
        await asyncio.sleep(LEFT_ALONE_S)
        while not await self.end_if_idle():
            await asyncio.sleep(LOOK_AGAIN_S)

    async def end_if_idle(self) -> bool:
        """End it unless something runs in its background."""
        if not await self.shell.hang_up(if_idle=True):
            return False
        self._is_over()
        return True

    def _stop_ending(self) -> None:
        if self._ending:
            self._ending.cancel()
        self._ending = None

    def drop(self) -> None:
        """Its node is gone: there is nothing left to end."""
        self._stop_ending()
        self.reading.cancel()

    async def finish(self) -> None:
        """The backend stops. Docker reads on what the background still prints."""
        self._stop_ending()
        if not self.printed.over:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.shell.hang_up(), timeout=5.0)
        self.drop()
        await asyncio.wait({self.reading})


def _message(data: bytes) -> dict[str, Any] | None:
    if not data.startswith(b"{"):
        return None
    try:
        message = json.loads(data)
    except ValueError:
        return None
    return message if message.get("type") in ("resize", "end") else None


def _size(given: Any) -> int:
    return min(max(given, 2), 1000) if isinstance(given, int) else 24


class Terminals:
    """Every shell of this backend."""

    def __init__(self) -> None:
        self._shells: dict[Key, Session] = {}  # to come back to
        self._all: set[Session] = set()  # and those that only have programs left
        self._opening: WeakValueDictionary[Key, asyncio.Lock] = WeakValueDictionary()

    async def serve(
        self, websocket: WebSocket, key: Key, start: Callable[[], Awaitable[Shell]]
    ) -> None:
        """Show ``key``'s shell, a new one if there is none, until either side ends.
        Raises ``TooManyShells``, and what ``start`` raises."""
        opening = self._opening.setdefault(key, asyncio.Lock())
        async with opening:
            session = self._shells.get(key) if key.browser else None
            if session is None or session.over:
                session = await self._open(key, start)
        viewer, listening = Viewer(websocket), None
        try:
            await session.show(viewer)
            listening = asyncio.create_task(viewer.listen(session))
            code = await viewer.left
        finally:
            session.leave(viewer)
            if listening:
                listening.cancel()
        if code:
            with contextlib.suppress(Exception):
                await websocket.close(code=code, reason=REASONS[code])

    async def _open(self, key: Key, start: Callable[[], Awaitable[Shell]]) -> Session:
        await self._make_room(key)
        session = Session(key, await start(), self._forget)
        self._all.add(session)
        if key.browser:
            self._shells[key] = session
        return session

    async def _make_room(self, key: Key) -> None:
        mine = [s for s in self._all if s.key.same_person(key)]
        if len(mine) < MAX_PER_PERSON:
            return
        alone = [s for s in mine if not s.viewer and not s.over]
        for session in sorted(alone, key=lambda s: s.left_at):
            if await session.end_if_idle():
                await asyncio.wait({session.reading}, timeout=3.0)
                return
        raise TooManyShells

    def _forget(self, session: Session) -> None:
        self._all.discard(session)
        if self._shells.get(session.key) is session:
            del self._shells[session.key]

    def open_on(
        self, user_id: str | None, browser: str | None, topology_id: str
    ) -> dict[str, bool]:
        """The nodes this person in this browser has a shell on, the oldest first, and
        whether a tab shows it now."""
        return {
            k.node_id: s.viewer is not None
            for k, s in self._shells.items()
            if (k.user_id, k.browser, k.topology_id) == (user_id, browser, topology_id)
            and not s.over
        }

    def visitors(self, topology_id: str, owner_id: str) -> set[tuple[str, str]]:
        """(who, node) for every terminal on screen in this lab that isn't its owner's."""
        return {
            (s.key.user_id, s.key.node_id)
            for s in list(self._all)  # asked from other threads too
            if s.key.topology_id == topology_id
            and s.key.user_id not in (None, owner_id)
            and s.viewer is not None
        }

    def lab_gone(self, topology_id: str) -> None:
        for session in self._all:
            if session.key.topology_id == topology_id:
                session.drop()

    async def shutdown(self) -> None:
        await asyncio.gather(*(s.finish() for s in list(self._all)), return_exceptions=True)
