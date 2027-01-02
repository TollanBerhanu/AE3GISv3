"""An interactive shell in a container: ``docker exec -it`` behind a PTY.

Given an already-resolved container name. No ``sudo`` (the daemon is reached through
the mounted socket). Who looks at the shell, and until when it stays, is
``services/terminals.py``'s.

What runs in the container is a *keeper*, which starts the shell and waits. Docker
closes a terminal once the process it was made for ends, and every line a program still
prints to it then fails: a web server started with ``&`` would answer nobody any more.
So that process is the keeper, which stays for as long as such programs run.
"""

from __future__ import annotations

import asyncio
import contextlib
import fcntl
import os
import pty
import re
import signal
import struct
import termios

# Prompt markers (OSC 133, the "shell integration" sequences terminals share):
# ``C`` when a command starts, ``D;<exit>`` when the prompt is back, ``P;k=s`` when
# the shell asks for the rest of an unfinished command (a loop, a heredoc), and our own
# ``X`` when the shell has ended. The browser's
# terminal consumes them (never drawn) to tell whether a typed command is still
# running. bash takes them from its environment; BusyBox ash only has prompts,
# so it reports ``D`` and ``P`` (through ``ENV``, read by interactive shells). An image
# whose rc files replace these just reports nothing.
_BASH_MARKERS = (
    r"""export PROMPT_COMMAND='printf "\033]133;D;%s\007" "$?"; """
    # The prompt says what the design calls the device, not the container's hostname.
    r"""[ -z "$AE3GIS_DEVICE" ] || PS1="${PS1//\\h/$AE3GIS_DEVICE}"'"""
    r""""${PROMPT_COMMAND:+;$PROMPT_COMMAND}"; """
    r"""export PS0='\e]133;C\a' PS2='> \[\e]133;P;k=s\a\]'; """
)
_ASH_MARKERS = (
    r"""printf '%s\n' 'PS1="\\[\\033]133;D\\007\\]${PS1:-\\w \\\$ }"' """
    r"""'PS2="> \\[\\033]133;P;k=s\\007\\]"' """
    r""">/tmp/ae3gis.shrc 2>/dev/null && export ENV=/tmp/ae3gis.shrc; """
)
SHELL_OVER = b"\x1b]133;X\x07"
# The first thing it prints: the keeper's process id.
_KEEPER_ID = re.compile(rb"\x1b\]7333;(\d+)\x07")

# From a variable, so that what `ps` shows in the node is one short line
# (``domain/pulse.py`` leaves it out of what runs there).
KEEPER_COMMAND = ["sh", "-lc", 'eval "$AE3GIS_TERMINAL"']

# A process's state, parent, group, session and its terminal's foreground group.
# Its name comes before them, in brackets, and may hold anything.
_ABOUT = r"""
about() {
  { read -r line <"/proc/$1/stat"; } 2>/dev/null || return 1
  set -- ${line##*) }
  state=$1 parent=$2 group=$3 session=$4 front=$6
}
# Runs, and has this terminal: also a program with a session of its own (setsid).
ours() {
  about "$1" || return 1
  case $state in T | t | Z | X) return 1 ;; esac
  [ "$session" = "$keeper" ] || [ "/proc/$1/fd/1" -ef "/proc/$keeper/fd/1" ]
}
"""

_KEEPER = (
    _ABOUT
    + r"""
keeper=$$
unset AE3GIS_TERMINAL
trap : INT QUIT  # Ctrl-C before the shell has taken the terminal
printf '\033]7333;%s\007' "$keeper"
mkdir -p /tmp
printf 'set horizontal-scroll-mode Off\nset enable-bracketed-paste Off\n' >/tmp/ae3gis.inputrc 2>/dev/null || true
export INPUTRC=/tmp/ae3gis.inputrc
if command -v bash >/dev/null 2>&1; then """
    + _BASH_MARKERS
    + r"""bash -il
elif command -v ash >/dev/null 2>&1; then """
    + _ASH_MARKERS
    + r"""ash -l
else sh -l; fi
printf '\033]133;X\007'
used() {
  for d in /proc/[0-9]*; do
    [ "${d#/proc/}" != "$keeper" ] && ours "${d#/proc/}" && return 0
  done
  return 1
}
while used; do sleep 2; done
"""
)

# End the shell and what runs in the foreground. A program gets a HUP, as from a
# terminal that closes; a shell a KILL, since on a HUP bash takes its background along.
_HANG_UP = (
    _ABOUT
    + r"""
keeper=$1 shell= front_ones= background=
about "$keeper" || exit 0
foreground=$front
for d in /proc/[0-9]*; do
  p=${d#/proc/}
  [ "$p" != "$keeper" ] && ours "$p" || continue
  if [ "$parent" = "$keeper" ]; then shell=$p
  elif [ "$group" = "$foreground" ]; then front_ones="$front_ones $p"
  else background=1; fi
done
[ "$2" = if_idle ] && [ -n "$background" ] && exit 3
[ -z "$shell" ] || kill -KILL "$shell"
for p in $front_ones; do
  read -r name <"/proc/$p/comm" || continue
  case $name in sh | bash | ash | dash) kill -KILL "$p" ;; *) kill -HUP "$p" ;; esac
done 2>/dev/null
exit 0
"""
)

CHUNK = 64 * 1024


def prompt_name(name: str) -> str:
    """A device's name as a prompt can show it: "Host A" -> ``host-a``."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:30]


# Typed (or pasted) and not taken yet by what runs in the terminal; more is dropped.
MAX_TYPED = 1024 * 1024


class DockerShell:
    """``engine.base.Shell`` in a container."""

    def __init__(self, container: str, fd: int, client: asyncio.subprocess.Process) -> None:
        self.container, self._fd, self._client = container, fd, client
        self._loop = asyncio.get_running_loop()
        self._keeper: str | None = None
        self._started = asyncio.Event()  # its keeper is known, or never will be
        self._head = b""  # printed so far, until then
        self._typed = bytearray()

    @classmethod
    async def start(cls, container: str, name: str = "") -> DockerShell:
        fd, theirs = pty.openpty()
        try:
            os.set_blocking(fd, False)
            _set_size(fd, 80, 24)
            client = await asyncio.create_subprocess_exec(
                *("docker", "exec", "-it"),
                *("-e", "TERM=xterm-256color", "-e", "COLUMNS=80", "-e", "LINES=24"),
                *("-e", f"AE3GIS_TERMINAL={_KEEPER}"),
                *("-e", f"AE3GIS_DEVICE={prompt_name(name)}"),
                container,
                *KEEPER_COMMAND,
                stdin=theirs,
                stdout=theirs,
                stderr=theirs,
            )
        except BaseException:
            os.close(fd)
            raise
        finally:
            os.close(theirs)
        return cls(container, fd, client)

    # Reading waits on the event loop, never in a thread: there are as many of these
    # as terminals, for hours.
    async def read(self) -> bytes:
        while True:
            await asyncio.sleep(0)  # others get their turn, however much it prints
            try:
                data = os.read(self._fd, CHUNK)
            except BlockingIOError:
                await self._ready()
                continue
            except OSError:  # Linux, once the client is gone
                data = b""
            if not self._started.is_set():
                self._head += data
                if found := _KEEPER_ID.search(self._head):
                    self._keeper = found[1].decode()
                if found or not data:
                    self._started.set()
            return data

    async def _ready(self) -> None:
        ready = self._loop.create_future()
        self._loop.add_reader(self._fd, lambda: ready.done() or ready.set_result(None))
        try:
            await ready
        finally:
            self._loop.remove_reader(self._fd)

    def write(self, data: bytes) -> None:
        if self._fd < 0:
            return
        waiting = bool(self._typed)
        self._typed += data[: MAX_TYPED - len(self._typed)]
        if not waiting:
            self._type()

    def _type(self) -> None:
        try:
            del self._typed[: os.write(self._fd, self._typed)]
        except BlockingIOError:
            pass
        except OSError:
            self._typed.clear()
        if self._typed:
            self._loop.add_writer(self._fd, self._type)
        else:
            self._loop.remove_writer(self._fd)

    def resize(self, cols: int, rows: int) -> None:
        if self._fd >= 0 and self._client.returncode is None:
            _set_size(self._fd, cols, rows)
            with contextlib.suppress(ProcessLookupError):
                self._client.send_signal(signal.SIGWINCH)

    async def hang_up(self, *, if_idle: bool = False) -> bool:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._started.wait(), timeout=5.0)
        if self._client.returncode is not None:
            return True
        if self._keeper is None:
            return False
        return await self._in_container(
            _HANG_UP, self._keeper, "if_idle" if if_idle else "always", timeout=10.0
        )

    async def _in_container(self, script: str, *args: str, timeout: float) -> bool:
        proc = await asyncio.create_subprocess_exec(
            *("docker", "exec", self.container, "sh", "-c", script, "ae3gis", *args),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            return await asyncio.wait_for(proc.wait(), timeout) == 0
        except TimeoutError:
            return False
        finally:
            if proc.returncode is None:
                proc.kill()

    async def close(self) -> None:
        self._started.set()
        self._loop.remove_writer(self._fd)
        fd, self._fd = self._fd, -1  # the number is somebody else's next
        os.close(fd)
        for end in (self._client.terminate, self._client.kill):
            # One that ended by itself is about to be gone.
            with contextlib.suppress(ProcessLookupError):
                end()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._client.wait(), timeout=2.0)
                return


def _set_size(fd: int, cols: int, rows: int) -> None:
    size = struct.pack("HHHH", min(max(rows, 1), 1000), min(max(cols, 1), 1000), 0, 0)
    fcntl.ioctl(fd, termios.TIOCSWINSZ, size)
