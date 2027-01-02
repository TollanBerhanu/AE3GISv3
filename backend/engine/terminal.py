"""Engine-agnostic interactive terminal: PTY <-> WebSocket bridge.

Given an already-resolved container name, bridges a browser xterm.js WebSocket
to an interactive shell via `docker exec -it`. No `sudo` (the daemon is reached
through the mounted socket). Adapted from the original ContainerLab exec
handler, minus the clab naming.
"""

from __future__ import annotations

import asyncio
import contextlib
import fcntl
import json
import logging
import os
import pty
import signal
import struct
import termios
import uuid

from fastapi import WebSocket, WebSocketDisconnect

log = logging.getLogger(__name__)


# Prompt markers (OSC 133, the "shell integration" sequences terminals share):
# ``C`` when a command starts, ``D;<exit>`` when the prompt is back, ``P;k=s`` when
# the shell asks for the rest of an unfinished command (a loop, a heredoc). The browser's
# terminal consumes them (never drawn) to tell whether a typed command is still
# running. bash takes them from its environment; BusyBox ash only has prompts,
# so it reports ``D`` and ``P`` (through ``ENV``, read by interactive shells). An image
# whose rc files replace these just reports nothing.
_BASH_MARKERS = (
    r"""export PROMPT_COMMAND='printf "\033]133;D;%s\007" "$?"'"""
    r""""${PROMPT_COMMAND:+;$PROMPT_COMMAND}"; """
    r"""export PS0='\e]133;C\a' PS2='> \[\e]133;P;k=s\a\]'; """
)
_ASH_MARKERS = (
    r"""printf '%s\n' 'PS1="\\[\\033]133;D\\007\\]${PS1:-\\w \\\$ }"' """
    r"""'PS2="> \\[\\033]133;P;k=s\\007\\]"' """
    r""">/tmp/ae3gis.shrc 2>/dev/null && export ENV=/tmp/ae3gis.shrc; """
)


def _pid_file(terminal: str) -> str:
    return f"/tmp/.ae3gis-term-{terminal}"


def _interactive_shell_command(terminal: str = "") -> list[str]:
    note_pid = f"echo $$ >{_pid_file(terminal)} 2>/dev/null; " if terminal else ""
    return [
        "sh",
        "-lc",
        (
            f"mkdir -p /tmp; {note_pid}"
            "printf 'set horizontal-scroll-mode Off\\nset enable-bracketed-paste Off\\n' >/tmp/ae3gis.inputrc 2>/dev/null || true; "
            "export INPUTRC=/tmp/ae3gis.inputrc; "
            f"if command -v bash >/dev/null 2>&1; then {_BASH_MARKERS}exec bash -il; "
            f"elif command -v ash >/dev/null 2>&1; then {_ASH_MARKERS}exec ash -l; "
            "else exec sh -l; fi"
        ),
    ]


def _end_shell_script(terminal: str) -> str:
    """End a terminal's shell and what it runs in the foreground (the kernel hangs
    that up with the shell). What was put in the background (``&``) goes on: a page
    reload must not stop a server a student started. KILL, since on a HUP bash
    would take those jobs along."""
    f = _pid_file(terminal)
    return f'read -r p <{f} && kill -KILL "$p"; rm -f {f}'


async def _end_shell(container_name: str, terminal: str, running: bool) -> None:
    """Docker leaves an exec running when its client goes: without this, every
    closed tab left a shell behind, and a ``yes`` in it kept a CPU core busy."""
    script = _end_shell_script(terminal) if running else f"rm -f {_pid_file(terminal)}"
    with contextlib.suppress(Exception):
        proc = await asyncio.create_subprocess_exec(
            "docker",
            "exec",
            container_name,
            "sh",
            "-c",
            script,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await asyncio.wait_for(proc.wait(), timeout=5.0)


async def bridge_terminal(websocket: WebSocket, container_name: str) -> None:
    """Run an interactive shell in `container_name`, bridged to `websocket`.

    The websocket must already be accepted by the caller.
    """
    proc = None
    master_fd = -1
    terminal = uuid.uuid4().hex[:12]

    def _resize(cols: int, rows: int) -> None:
        nonlocal proc, master_fd
        cols = max(1, int(cols))
        rows = max(1, int(rows))
        fcntl.ioctl(master_fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        if proc is not None and proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.send_signal(signal.SIGWINCH)

    try:
        master_fd, slave_fd = pty.openpty()
        _resize(80, 24)
        try:
            proc = await asyncio.create_subprocess_exec(
                "docker",
                "exec",
                "-e",
                "TERM=xterm-256color",
                "-e",
                "COLUMNS=80",
                "-e",
                "LINES=24",
                "-it",
                container_name,
                *_interactive_shell_command(terminal),
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
            )
        finally:
            os.close(slave_fd)

        loop = asyncio.get_running_loop()
        read_queue: asyncio.Queue[bytes] = asyncio.Queue()

        def _on_readable() -> None:
            try:
                data = os.read(master_fd, 4096)
                read_queue.put_nowait(data if data else b"")
            except OSError:
                read_queue.put_nowait(b"")
                loop.remove_reader(master_fd)

        loop.add_reader(master_fd, _on_readable)

        async def _read_pty() -> None:
            while True:
                data = await read_queue.get()
                if not data:
                    break
                with contextlib.suppress(Exception):
                    await websocket.send_bytes(data)

        async def _write_pty() -> None:
            while True:
                try:
                    msg = await websocket.receive()
                    if msg.get("type") != "websocket.receive":
                        if msg.get("type") in ("websocket.disconnect", "websocket.close"):
                            break
                        continue
                    data = msg.get("bytes") if msg.get("bytes") is not None else msg.get("text", "")
                    if isinstance(data, str):
                        data = data.encode("utf-8")
                    try:
                        payload = json.loads(data.decode("utf-8", "ignore"))
                        if isinstance(payload, dict) and payload.get("type") == "resize":
                            _resize(payload.get("cols", 80), payload.get("rows", 24))
                            continue
                    except (json.JSONDecodeError, TypeError, ValueError):
                        pass
                    os.write(master_fd, data)
                except WebSocketDisconnect:
                    break
                except Exception:
                    break

        read_task = asyncio.create_task(_read_pty())
        write_task = asyncio.create_task(_write_pty())
        try:
            done, _ = await asyncio.wait(
                [read_task, write_task], return_when=asyncio.FIRST_COMPLETED
            )
            if read_task in done:  # the shell ended by itself: let its client go too
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(proc.wait(), timeout=2.0)
        finally:
            loop.remove_reader(master_fd)
            for t in (read_task, write_task):
                t.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await t

        with contextlib.suppress(Exception):
            await websocket.send_text("\r\n[session ended]\r\n")
    except WebSocketDisconnect:
        pass
    finally:
        if master_fd >= 0:
            with contextlib.suppress(OSError):
                os.close(master_fd)
        if proc:
            await _end_shell(container_name, terminal, running=proc.returncode is None)
        if proc and proc.returncode is None:
            proc.terminate()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(proc.wait(), timeout=2.0)
