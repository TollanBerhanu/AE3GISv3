"""A terminal's shell ends with its tab: Docker would leave it running."""

from __future__ import annotations

import asyncio
import re

from engine.terminal import bridge_terminal


class Browser:
    """The WebSocket's other end."""

    def __init__(self) -> None:
        self.inbox: asyncio.Queue = asyncio.Queue()
        self.screen = b""

    async def receive(self):
        return await self.inbox.get()

    async def send_bytes(self, data: bytes) -> None:
        self.screen += data

    async def send_text(self, _text: str) -> None:
        pass

    def types(self, text: str) -> None:
        self.inbox.put_nowait({"type": "websocket.receive", "text": text})

    def leaves(self) -> None:
        self.inbox.put_nowait({"type": "websocket.disconnect"})


def _docker_calls(tmp_path, monkeypatch, how: str) -> list[str]:
    """Run a terminal against a stand-in ``docker`` that notes each call; its
    "shell" ends at the first line typed."""
    calls = tmp_path / "calls"
    docker = tmp_path / "docker"
    docker.write_text(
        "#!/bin/sh\n"
        f'echo "$*" | tr "\\n" " " >>{calls}; echo >>{calls}\n'
        'case "$*" in *-it*) echo ready; read -r line;; esac\n'
    )
    docker.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")

    async def run() -> None:
        browser = Browser()
        terminal = asyncio.create_task(bridge_terminal(browser, "node1"))
        while b"ready" not in browser.screen:
            await asyncio.sleep(0.02)
        browser.leaves() if how == "leaves" else browser.types("exit\n")
        await terminal

    asyncio.run(asyncio.wait_for(run(), 15))
    return calls.read_text().splitlines()


def test_closing_the_tab_ends_the_shell(tmp_path, monkeypatch):
    shell, end = _docker_calls(tmp_path, monkeypatch, "leaves")
    pid_file = re.search(r"echo \$\$ >(\S+)", shell)[1]
    assert end.startswith("exec node1 sh -c") and f"<{pid_file} && kill -KILL" in end


def test_a_shell_that_ended_itself_is_not_looked_for(tmp_path, monkeypatch):
    shell, end = _docker_calls(tmp_path, monkeypatch, "exits")
    pid_file = re.search(r"echo \$\$ >(\S+)", shell)[1]
    assert end == f"exec node1 sh -c rm -f {pid_file} "
