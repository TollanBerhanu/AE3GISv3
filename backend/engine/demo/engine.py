"""``./start.sh --demo`` and ``AE3GIS_ENGINE=fake``: labs without containers.

The in-memory engine, with devices one can type in. What a command prints, which
links move and whether an exercise's goal is met all follow from the lab's own
addresses, routes and files (``net``, ``node``, ``shell``). Numbers no lesson rests on
(CPU, memory, throughput) are made up, as in the in-memory engine.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from ipaddress import IPv4Address
from typing import TYPE_CHECKING, Any

from domain.images import LABEL_FINGERPRINT
from domain.pcap import global_header, record
from domain.plan import LabPlan
from engine import fake_tools as tools
from engine.base import EngineState, ImageInfo, Progress, SidecarSpec
from engine.demo import frames
from engine.demo.net import Net
from engine.demo.node import Files, Node
from engine.demo.shell import Shell, Streams
from engine.demo.terminal import Terminal
from engine.fake import LOCAL_PREFIX, FakeEngine, FakeExec, FakeSidecar, _Lab

if TYPE_CHECKING:
    from fastapi import WebSocket

MARKERS = ("AE3GIS_BG", "AE3GIS_EX")
START_S = 0.25  # one device; a large lab takes START_MAX_S in all
START_MAX_S = 5.0
WEB_PAGE = """<!doctype html><html><head><title>Demo</title></head>
<body style="font-family:sans-serif;max-width:32rem;margin:4rem auto;line-height:1.5">
<h1>A simulated device</h1>
<p>On a real lab, this is where the device's own web page shows: the operator's screen
of a plant, for example. This demo has no containers, so there is no page to show.</p>
</body></html>"""


class DemoExec(FakeExec):
    """A command run in a simulated device."""

    engine: DemoEngine

    def __init__(
        self, engine: DemoEngine, node: Node, argv: list[str], lab: _Lab, *, quiet: bool = False
    ) -> None:
        super().__init__(engine, node.plan.id, argv, lab)
        self.node, self.quiet = node, quiet

    def emit(self, stream: str, data: bytes) -> None:
        if not self.quiet:
            super().emit(stream, data)

    async def _run(self) -> None:
        marker = next((self.env[m] for m in MARKERS if m in self.env), None)
        io = Streams(
            lambda text: self.emit("stdout", text.encode()),
            lambda text: self.emit("stderr", text.encode()),
            self.signalled,
        )
        try:
            self.exit(await Shell(self.node, marker=marker).run(self.command, io))
        except asyncio.CancelledError:
            self.exit(-1)


class DemoCapture(FakeSidecar):
    """A capture: what really crosses the interface's link, and nothing else."""

    engine: DemoEngine

    async def _tcpdump(self) -> None:
        argv = self.spec.command
        iface = argv[argv.index("-i") + 1] if "-i" in argv else "eth0"
        limit = int(argv[argv.index("-c") + 1]) if "-c" in argv else None
        try:
            wanted = frames.matcher(filter_of(argv))
        except ValueError as exc:
            self.emit("stderr", f"tcpdump: {exc}\n".encode())
            self.exit(1)
            return
        self.emit("stderr", tools.tcpdump_banner(iface))
        self.emit("stdout", global_header())
        count = 0

        def on_frame(frame: bytes) -> None:
            nonlocal count
            if wanted(frame) and (limit is None or count < limit):
                count += 1
                self.emit("stdout", record(time.time(), frame))
                if count == limit:
                    self.signalled.set()

        untap = self.engine.tap(self.lab, self.node_id, iface, on_frame)
        try:
            await self.signalled.wait()
        finally:
            untap()
        self.emit("stderr", tools.tcpdump_totals(count))
        self.exit(0)


class DemoEngine(FakeEngine):
    """See the module's docstring."""

    def __init__(self) -> None:
        super().__init__()
        self.build_delay = 0.5  # visible progress when driving the UI
        self.traffic_interval = 1.0  # iperf3 reports once a second, as it does for real
        self.start_s = START_S
        self.devices: dict[str, dict[str, Node]] = {}  # lab hash -> node id -> device
        self.nets: dict[str, Net] = {}
        self.saved: dict[str, Files] = {}  # a saved device's image -> its files

    # ── labs ──
    async def deploy(self, plan: LabPlan, on_progress: Progress) -> EngineState:
        pause = min(self.start_s, START_MAX_S / max(len(plan.nodes), 1))
        for n in plan.nodes:
            await asyncio.sleep(pause)
            on_progress(f"Started {n.machine_name}")
        state = await super().deploy(plan, on_progress)
        self._forget(state.lab_hash)
        net = self.nets[state.lab_hash] = Net(plan)
        devices = self.devices[state.lab_hash] = {}
        for n in plan.nodes:
            files = self.saved.get(n.image)
            Node(n, net, devices, files.copy() if files else None)
        return state

    def _forget(self, lab_hash: str) -> None:
        self.nets.pop(lab_hash, None)
        for node in self.devices.pop(lab_hash, {}).values():
            node.shut_down()

    async def destroy(self, state: EngineState) -> None:
        await super().destroy(state)
        self._forget(self._hash(state))

    async def purge(self, lab_hash: str) -> None:
        await super().purge(lab_hash)
        self._forget(lab_hash)

    def _local(self, ref: str) -> ImageInfo | None:
        """Every image is there, and up to date; a saved device's while it is kept."""
        found = super()._local(ref)
        if found is None and ref.startswith(LOCAL_PREFIX) and "/snapshot/" not in ref:
            labels = {LABEL_FINGERPRINT: "demo"}
            return ImageInfo(ref=ref, id=f"sha256:{abs(hash(ref)):x}", labels=labels)
        return found

    # ── saved state: the files, as in a real lab ──
    async def snapshot_nodes(
        self, state: EngineState, repository: str, tag_suffix: str, on_progress: Progress
    ) -> dict[str, str]:
        refs = await super().snapshot_nodes(state, repository, tag_suffix, on_progress)
        devices = self.devices.get(self._hash(state), {})
        self.saved |= {ref: devices[n].files.copy() for n, ref in refs.items() if n in devices}
        return refs

    async def tag_images(self, tags: dict[str, str]) -> None:
        await super().tag_images(tags)
        self.saved |= {new: self.saved[ref].copy() for ref, new in tags.items()}

    async def remove_images(self, refs: list[str]) -> None:
        await super().remove_images(refs)
        self.saved = {ref: files for ref, files in self.saved.items() if ref in self.snapshots}

    # ── commands ──
    def _device(self, state: EngineState, node_id: str) -> tuple[_Lab, Node]:
        lab = self._lab_for(state)
        node = self.devices.get(lab.state.lab_hash, {}).get(node_id)
        if node is None or node_id not in lab.running:
            raise LookupError(f"Device '{node_id}' is not running")
        return lab, node

    async def resolve_container(self, state: EngineState, node_id: str) -> str:
        return self._device(state, node_id)[1].plan.machine_name

    async def open_terminal(
        self, websocket: WebSocket, state: EngineState, node_id: str, container: str
    ) -> None:
        _, node = self._device(state, node_id)
        await Terminal(websocket, node).run()

    async def exec_stream(self, state: EngineState, node_id: str, argv: list[str]) -> FakeExec:
        lab, node = self._device(state, node_id)
        ex = DemoExec(self, node, argv, lab)
        ex.start()
        return ex

    async def exec_output(
        self, state: EngineState, node_id: str, argv: list[str], *, timeout: float = 10.0
    ) -> tuple[int, bytes, bytes]:
        lab, node = self._device(state, node_id)
        if argv[:1] == ["curl"]:  # the web-UI relay
            page = WEB_PAGE.encode()
            head = f"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Length: {len(page)}"
            return 0, f"{head}\r\n\r\n".encode() + page, b""
        if argv[:2] == ["sh", "-c"]:
            self.marked_alive[node_id] = {p.marker for p in node.procs.values() if p.marker}
            played = self._marked_script(node_id, argv[-1])
            left = self.marked_alive.pop(node_id)
            if played:
                for p in list(node.procs.values()):
                    if p.marker and p.marker not in left:
                        node.end(p)
                return played
        ex = DemoExec(self, node, argv, lab)
        ex.start()
        out: dict[str, list[bytes]] = {"stdout": [], "stderr": []}
        try:
            code = await asyncio.wait_for(
                ex.pump(out["stdout"].append, out["stderr"].append), timeout=timeout
            )
        except TimeoutError:
            code = 124
        return code, b"".join(out["stdout"]), b"".join(out["stderr"])

    async def exec_detached(
        self, state: EngineState, commands: list[tuple[str, list[str]]], *, parallel: int = 16
    ) -> list[str | None]:
        out: list[str | None] = []
        for node_id, argv in commands:
            try:
                lab, node = self._device(state, node_id)
            except LookupError as exc:
                out.append(str(exc))
                continue
            DemoExec(self, node, argv, lab, quiet=True).start()
            out.append(None)
        return out

    # ── what the simulated helpers ask ──
    def _by_pid(self, pid: int) -> tuple[Net, str] | None:
        lab, node_id = self.lab_for_pid(pid), self.node_for_pid(pid)
        net = self.nets.get(lab.state.lab_hash) if lab else None
        return (net, node_id) if net and node_id else None

    def reaches(self, pid: int, address: str, port: int) -> bool:
        found = self._by_pid(pid)
        if found is None:
            return False
        net, node_id = found
        there, back = net.round_trip(node_id, IPv4Address(address))
        net.touch(there)
        if back is None or not back.ok or net.send(there, back) is None:
            return False
        net.touch(back)
        if not port:
            return True
        lab = self.lab_for_pid(pid)
        devices = self.devices[lab.state.lab_hash] if lab else {}
        last = there.hops[-1][0] if there.hops else node_id
        return last in devices and devices[last].listening(port) is not None

    def carry(self, pid: int, address: str, port: int = 0, protocol: str = "tcp") -> bool:
        found = self._by_pid(pid)
        if found is None:
            return False
        net, node_id = found
        to = IPv4Address(address)
        there, back = net.round_trip(node_id, to)
        net.touch(there)
        if back is None or not back.ok or there.source is None:
            return False
        net.touch(back)
        data = bytes(512)
        if protocol == "udp":
            net.show(there, frames.udp(there.source, 41000, to, port, data))
            net.show(back, frames.udp(to, port, there.source, 41000, data))
        else:
            talk = frames.Talk(there.source, to, port)
            net.show(there, *talk.asks("." * 512))
            net.show(back, talk.heard())
        return True

    def tc(self, pid: int, argv: list[str]) -> tuple[int, str]:
        found = self._by_pid(pid)
        if found is None:
            return 1, "no such process"
        net, node_id = found
        key = (node_id, argv[argv.index("dev") + 1])
        if "netem" in argv:
            net.conditions[key] = argv[argv.index("netem") + 1 :]
        elif net.conditions.pop(key, None) is None:
            return 2, "Error: Cannot delete qdisc with handle of zero."
        return 0, ""

    def moving(self, lab: _Lab, link: dict[str, Any], busy: set[str]) -> bool:
        net = self.nets.get(lab.state.lab_hash)
        return net is not None and net.busy(link["collision_domain"])

    def node_processes(self, lab: _Lab, node_id: str) -> list[tuple[str, str]]:
        node = self.devices.get(lab.state.lab_hash, {}).get(node_id)
        return [(p.name, p.cmdline) for p in node.procs.values()] if node else []

    def tap(
        self, lab: _Lab, node_id: str, iface: str, on_frame: Callable[[bytes], None]
    ) -> Callable[[], None]:
        net = self.nets.get(lab.state.lab_hash)
        link = net.hosts[node_id].ifaces.get(iface) if net and node_id in net.hosts else None
        if net is None or link is None or link.segment is None:
            return lambda: None
        return net.tap(link.segment, on_frame)

    def captures(self, argv: list[str], frame: bytes) -> bool:
        try:
            return frames.matcher(filter_of(argv))(frame)
        except ValueError:  # one the demo can't read: better too much than nothing
            return True

    async def start_sidecar(self, state: EngineState, spec: SidecarSpec) -> FakeSidecar:
        lab, _ = self._device(state, spec.node_id)
        sidecar = DemoCapture(self, spec, lab)
        self.sidecars[sidecar.name] = sidecar
        sidecar.start()
        return sidecar


def filter_of(argv: list[str]) -> list[str]:
    """The filter of a tcpdump command line: what follows ``--``."""
    return argv[argv.index("--") + 1 :] if "--" in argv else []
