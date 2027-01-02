"""A simulated device: its files, and what runs in it."""

from __future__ import annotations

import asyncio
import posixpath
import time
from dataclasses import dataclass

from domain.plan import NodePlan
from engine.demo.net import Host, Net

HOME = "/root"
# What a device starts with; the rest of a real image's files isn't there.
DIRS = ("/", "/bin", "/etc", "/home", HOME, "/srv", "/tmp", "/usr", "/var", "/var/log")


class NoSuchFile(Exception):
    pass


class Files:
    """Text files by absolute path. Folders are kept too, since one can be empty."""

    def __init__(self) -> None:
        self.text: dict[str, str] = {}
        self.dirs: set[str] = set(DIRS)

    def copy(self) -> Files:
        new = Files()
        new.text, new.dirs = dict(self.text), set(self.dirs)
        return new

    def is_dir(self, path: str) -> bool:
        return path in self.dirs

    def exists(self, path: str) -> bool:
        return path in self.dirs or path in self.text

    def read(self, path: str) -> str:
        if path == "/dev/null":
            return ""
        if path in self.dirs:
            raise NoSuchFile("Is a directory")
        if path not in self.text:
            raise NoSuchFile("No such file or directory")
        return self.text[path]

    def write(self, path: str, text: str, *, append: bool = False) -> None:
        if path == "/dev/null":
            return
        if path in self.dirs:
            raise NoSuchFile("Is a directory")
        if posixpath.dirname(path) not in self.dirs:
            raise NoSuchFile("No such file or directory")
        self.text[path] = (self.text.get(path, "") if append else "") + text

    def mkdir(self, path: str) -> None:
        while path not in self.dirs:
            self.dirs.add(path)
            path = posixpath.dirname(path)

    def listed(self, folder: str) -> list[str]:
        return sorted(
            posixpath.basename(p)
            for p in (*self.dirs, *self.text)
            if p != "/" and posixpath.dirname(p) == folder
        )

    def remove(self, path: str) -> None:
        under = path.rstrip("/") + "/"
        self.text = {p: t for p, t in self.text.items() if p != path and not p.startswith(under)}
        self.dirs = {p for p in self.dirs if p != path and not p.startswith(under)} | {"/"}


@dataclass
class Proc:
    pid: int
    name: str
    cmdline: str
    started: float
    stop: asyncio.Event
    # The run it belongs to (``AE3GIS_BG=…``), so that it can be found and ended.
    marker: str | None = None
    # A web server: where it listens, and the folder it serves.
    port: int | None = None
    folder: str = "/"


class Node:
    def __init__(
        self,
        plan: NodePlan,
        net: Net,
        peers: dict[str, Node] | None = None,
        files: Files | None = None,
    ) -> None:
        """``peers``: the lab's devices by id, this one included."""
        self.plan, self.net = plan, net
        self.peers = peers if peers is not None else {}
        self.peers[plan.id] = self
        self.gone = asyncio.Event()  # the lab was destroyed
        self.host: Host = net.hosts[plan.id]
        self.files = files or self._fresh()
        self.procs: dict[int, Proc] = {}
        self.next_pid = 20

    def _fresh(self) -> Files:
        files = Files()
        files.write("/etc/hostname", f"{self.plan.machine_name}\n")
        names = ["127.0.0.1 localhost"]
        names += [
            f"{a.ip} {self.plan.machine_name}"
            for i in self.host.ifaces.values()
            for a in i.addresses
        ]
        files.write("/etc/hosts", "\n".join(names) + "\n")
        return files

    def start(
        self, name: str, cmdline: str, stop: asyncio.Event, marker: str | None = None
    ) -> Proc:
        """``stop``: what ends it, when it is told to."""
        proc = Proc(self.next_pid, name, cmdline, time.time(), stop, marker)
        self.next_pid += 1
        self.procs[proc.pid] = proc
        return proc

    def end(self, proc: Proc) -> None:
        proc.stop.set()
        self.procs.pop(proc.pid, None)

    def shut_down(self) -> None:
        for proc in list(self.procs.values()):
            self.end(proc)
        self.gone.set()

    def listening(self, port: int) -> Proc | None:
        return next((p for p in self.procs.values() if p.port == port), None)

    def page(self, server: Proc, path: str) -> tuple[int, str]:
        """What a web server answers: the file, the folder's ``index.html``, else its list."""
        at = posixpath.normpath(posixpath.join(server.folder, path.lstrip("/")))
        if self.files.is_dir(at):
            index = posixpath.join(at, "index.html")
            if index not in self.files.text:
                rows = "\n".join(f'<li><a href="{n}">{n}</a></li>' for n in self.files.listed(at))
                title = f"Directory listing for {path}"
                return 200, (
                    f"<!DOCTYPE HTML>\n<html>\n<head><title>{title}</title></head>\n<body>\n"
                    f"<h1>{title}</h1>\n<hr>\n<ul>\n{rows}\n</ul>\n<hr>\n</body>\n</html>\n"
                )
            at = index
        try:
            return 200, self.files.read(at)
        except NoSuchFile:
            return 404, "<h1>Error response</h1>\n<p>Error code: 404</p>\n<p>File not found.</p>\n"
