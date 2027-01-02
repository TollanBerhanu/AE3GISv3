"""A shell in a container: how it starts, ends, and what it leaves running.

Against stand-ins for ``docker``: one that notes its calls, and (on Linux, like the
containers) one that runs the command right here, in a terminal of its own.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import shutil
import sys
import time
from pathlib import Path

import pytest

from domain.pulse import TERMINAL_KEEPER
from engine.terminal import KEEPER_COMMAND, SHELL_OVER, DockerShell


def stand_in(tmp_path, monkeypatch, script: str) -> None:
    docker = tmp_path / "docker"
    docker.write_text(f"#!/bin/sh\n{script}")
    docker.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")


async def seen(shell: DockerShell, text: bytes, *, within: float = 10) -> bytes:
    printed = b""
    async with asyncio.timeout(within):
        while text not in printed:
            data = await shell.read()
            assert data, f"closed before {text!r}: {printed!r}"
            printed += data
    return printed


async def closes(shell: DockerShell, *, within: float = 10) -> bytes:
    printed = b""
    async with asyncio.timeout(within):
        while data := await shell.read():
            printed += data
    return printed


@pytest.fixture
def calls(tmp_path, monkeypatch):
    """Every ``docker`` command; the "shell" ends at the first line typed."""
    log = tmp_path / "calls"
    stand_in(
        tmp_path,
        monkeypatch,
        f'echo "$*" | tr "\\n" " " >>{log}; echo >>{log}\n'
        'case "$*" in *-it*) printf "\\033]7333;4711\\007ready"; read -r line; echo "$line";; esac\n',
    )
    return lambda: log.read_text().splitlines()


def test_hanging_up_names_the_shells_keeper(calls):
    async def go():
        shell = await DockerShell.start("node1")
        await seen(shell, b"ready")
        assert await shell.hang_up()
        assert await shell.hang_up(if_idle=True)
        await shell.close()

    asyncio.run(go())
    started, now, if_idle = calls()
    assert started.startswith("exec -it ") and started.rstrip().endswith(
        "node1 " + " ".join(KEEPER_COMMAND)
    )
    assert now.startswith("exec node1 sh -c") and now.rstrip().endswith("ae3gis 4711 always")
    assert if_idle.rstrip().endswith("ae3gis 4711 if_idle")


def test_a_shell_that_is_gone_is_not_looked_for(calls):
    async def go():
        shell = await DockerShell.start("node1")
        shell.write(b"bye\r")
        assert b"bye" in await closes(shell)
        await shell._client.wait()
        assert await shell.hang_up()
        await shell.close()

    asyncio.run(go())
    assert len(calls()) == 1


def test_nothing_is_left_of_a_closed_one(calls):
    async def go():
        before = len(os.listdir("/dev/fd"))
        for _ in range(3):
            shell = await DockerShell.start("node1")
            await seen(shell, b"ready")
            await shell.close()
            assert shell._client.returncode is not None
            shell.write(b"late")  # the browser doesn't know yet
            shell.resize(80, 24)
        assert len(os.listdir("/dev/fd")) == before

    asyncio.run(go())


def test_a_long_paste_holds_up_nobody(tmp_path, monkeypatch):
    stand_in(
        tmp_path, monkeypatch, "stty raw -echo; printf ready; sleep 1; head -c 200000 | wc -c\n"
    )

    async def go():
        shell = await DockerShell.start("node1")
        await seen(shell, b"ready")
        started = time.monotonic()
        shell.write(b"x" * 200_000)
        assert time.monotonic() - started < 0.5
        assert b"200000" in await seen(shell, b"200000")
        await shell.close()

    asyncio.run(go())


def test_the_live_view_knows_the_keeper():
    assert " ".join(KEEPER_COMMAND) == TERMINAL_KEEPER


# ── what runs in the container ──

linux_only = pytest.mark.skipif(
    sys.platform != "linux" or not shutil.which("setsid"), reason="needs Linux's /proc"
)


@pytest.fixture
def here(tmp_path, monkeypatch):
    """``docker exec``, without the container."""
    monkeypatch.setenv("HOME", str(tmp_path))
    stand_in(
        tmp_path,
        monkeypatch,
        'shift; run=\nwhile :; do case $1 in -it) run="setsid -c -w"; shift;;\n'
        '-e) export "$2"; shift 2;; *) break;; esac; done\nshift; exec $run "$@"\n',
    )


def running() -> list[str]:
    found = []
    for cmdline in Path("/proc").glob("[0-9]*/cmdline"):
        with contextlib.suppress(OSError):  # ended meanwhile
            found.append(cmdline.read_text())
    return found


@linux_only
def test_the_background_goes_on_and_is_read(here, tmp_path):
    flag = tmp_path / "ticking"
    flag.touch()

    async def go():
        shell = await DockerShell.start("node1")
        await seen(shell, b"\x1b]133;D;0\x07")
        shell.write(f"(while [ -e {flag} ]; do echo tick; sleep 0.1; done) &\r".encode())
        shell.write(b"sleep 1234\r")
        await seen(shell, b"tick\r\ntick")
        assert not await shell.hang_up(if_idle=True)
        assert await shell.hang_up()
        await seen(shell, SHELL_OVER)
        await seen(shell, b"tick\r\ntick\r\ntick\r\ntick")
        # What was in the foreground ended with the shell.
        assert "sleep\0001234\0" not in running()
        flag.unlink()
        await closes(shell)
        await shell.close()

    asyncio.run(go())


@linux_only
def test_an_idle_shell_ends_with_its_terminal(here):
    async def go():
        for how in ("exit", "hang up", "stopped"):
            shell = await DockerShell.start("node1")
            await seen(shell, b"\x1b]133;D;0\x07")
            if how == "stopped":  # with Ctrl-Z: it does nothing, so nothing waits for it
                shell.write(b"sleep 1234\r")
                await asyncio.sleep(0.5)
                shell.write(b"\x1a")
                await seen(shell, b"Stopped")
            if how == "exit":
                shell.write(b"exit\r")
            else:
                assert await shell.hang_up(if_idle=True)
            assert SHELL_OVER in await closes(shell)
            await shell.close()

    asyncio.run(go())
