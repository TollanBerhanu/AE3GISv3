"""A recording's capture: every capture point of every group, from one helper.

The netns driver (``services.netns_driver``) in ``capture`` mode runs one
tcpdump per point inside its node's network namespace. Each tcpdump writes
pcap chunks itself into the recording's directory (the helper mounts the
backend's data volume at the same path), starting a new file every
``chunk_s`` seconds: no packet passes through the backend, so a recording of
thousands of interfaces over days holds the same memory as one of a minute.
The helper reports readiness, exits and, every few seconds, each point's
packets, kernel drops, bytes and files.

Points are ``{id, group, endpoint, dir, …}`` (``domain.datasets.groups``);
``dir`` is relative to the recording's directory.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from pathlib import Path
from typing import Any

from config import Settings
from domain.datasets.groups import tcpdump_argv
from engine.base import DeploymentEngine
from services.netns_driver import NetnsDriver

STATS_EVERY_S = 5.0


class CaptureSet:
    """The points' live state, fed by the helper's events (any thread)."""

    def __init__(self, points: list[dict[str, Any]]) -> None:
        self.points = points
        self.state: dict[str, dict[str, Any]] = {
            p["id"]: {
                "status": "starting",  # starting | ready | failed | stopped
                "packets": 0,
                "dropped": 0,
                "bytes": 0,
                "files": 0,
                "error": "",
                "exit": None,
            }
            for p in points
        }
        self.stopping = False
        self.last_stats = 0.0

    def on_event(self, evt: dict[str, Any]) -> None:
        k = evt.get("k")
        st = self.state.get(str(evt.get("p") or ""))
        if k == "ready" and st is not None:
            if st["status"] == "starting":
                st["status"] = "ready"
        elif k == "exit" and st is not None:
            st["exit"] = evt.get("code")
            if self.stopping and st["status"] == "ready":
                st["status"] = "stopped"
            else:
                st["status"] = "failed"
                st["error"] = st["error"] or f"tcpdump exited ({evt.get('code')})"
        elif k == "err" and st is not None:
            st["error"] = str(evt.get("line") or "")[:300]
        elif k == "stats":
            self.last_stats = time.time()
            for pid, values in (evt.get("points") or {}).items():
                s = self.state.get(pid)
                if s is not None and isinstance(values, list) and len(values) == 4:
                    s["packets"], s["dropped"], s["bytes"], s["files"] = (int(v) for v in values)

    def settled(self) -> bool:
        return all(s["status"] != "starting" for s in self.state.values())

    def live(self) -> list[str]:
        return [pid for pid, s in self.state.items() if s["status"] == "ready"]

    def total_bytes(self) -> int:
        return sum(s["bytes"] for s in self.state.values())

    def by_group(self) -> dict[str, dict[str, int]]:
        out: dict[str, dict[str, int]] = {}
        for p in self.points:
            s = self.state[p["id"]]
            g = out.setdefault(
                p["group"],
                {"points": 0, "ready": 0, "failed": 0, "packets": 0, "dropped": 0, "bytes": 0},
            )
            g["points"] += 1
            g["ready"] += s["status"] in ("ready", "stopped")
            g["failed"] += s["status"] == "failed"
            g["packets"] += s["packets"]
            g["dropped"] += s["dropped"]
            g["bytes"] += s["bytes"]
        return out


class GroupCapture:
    """Start, follow and stop a recording's capture helper."""

    def __init__(
        self,
        engine: DeploymentEngine,
        settings: Settings,
        *,
        image: str,
        job_id: str,
        owner: str,
        lab_hash: str,
        points: list[dict[str, Any]],
        directory: Path,
        chunk_s: int,
    ) -> None:
        self.engine = engine
        self.settings = settings
        self.image = image
        self.job_id = job_id
        self.owner = owner
        self.lab_hash = lab_hash
        self.points = points
        self.directory = directory
        self.chunk_s = chunk_s
        self.set = CaptureSet(points)
        self.driver: NetnsDriver | None = None

    async def mount(self) -> dict[str, str]:
        """The data volume, mounted where the backend sees it."""
        if self.settings.data_mount:
            target = str(self.settings.data_dir.resolve())
            return {self.settings.data_mount: target}
        source, target = await self.engine.data_mount(str(self.directory.resolve()))
        return {source: target}

    def spec(self, pids: dict[str, int]) -> dict[str, Any]:
        base = self.directory.resolve()
        out = []
        for p in self.points:
            ep = p["endpoint"]
            pid = pids.get(ep["node_id"])
            if pid is None:
                st = self.set.state[p["id"]]
                st["status"], st["error"] = "failed", f"{ep['machine']} is not running"
                continue
            d = str(base / p["dir"])
            out.append(
                {
                    "id": p["id"],
                    "pid": pid,
                    "dir": d,
                    "argv": tcpdump_argv(
                        ep["interface"],
                        d,
                        bpf=p.get("bpf") or "",
                        direction=p.get("direction"),
                        snaplen=int(p.get("snaplen") or 0),
                        chunk_s=self.chunk_s,
                        buffer_kib=self.settings.dataset_capture_buffer_kib,
                    ),
                }
            )
        return {
            "mode": "capture",
            "stats_every_s": STATS_EVERY_S,
            "grace_s": 10,
            "points": out,
        }

    async def start(self, pids: dict[str, int]) -> None:
        volumes = await self.mount()
        for p in self.points:
            (self.directory / p["dir"]).mkdir(parents=True, exist_ok=True)
        self.driver = NetnsDriver(
            self.engine,
            self.settings,
            image=self.image,
            job_id=self.job_id,
            owner=self.owner,
            lab_hash=self.lab_hash,
            purpose="capture",
            volumes=volumes,
        )
        await self.driver.start(self.spec(pids), self.set.on_event)

    async def wait_ready(self, timeout: float) -> None:
        """Until every point is listening or failed, the helper failed, or
        ``timeout`` passed (points still starting then count as failed)."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and not self.set.settled():
            if self.driver is None or self.driver.exited or self.driver.error:
                break
            await asyncio.sleep(0.1)
        why = self.why() if self.driver and (self.driver.exited or self.driver.error) else ""
        for s in self.set.state.values():
            if s["status"] == "starting":
                s["status"] = "failed"
                s["error"] = s["error"] or why or f"not listening after {timeout:.0f}s"

    @property
    def exited(self) -> bool:
        return self.driver is None or self.driver.exited

    def why(self) -> str:
        return self.driver.why() if self.driver else "the capture helper did not start"

    async def stop(self, timeout: float = 30.0) -> None:
        """Stop every tcpdump (each flushes its last chunk); the last stats
        arrive before the helper says it is done."""
        self.set.stopping = True
        if self.driver is not None:
            await self.driver.stop(timeout)
            # The pump may still be handing over the final lines.
            with contextlib.suppress(Exception):
                await self.driver.wait_done(2.0)

    async def remove(self) -> None:
        if self.driver is not None:
            await self.driver.remove()


def chunks(directory: Path, point_dir: str) -> list[Path]:
    """A point's pcap chunks, oldest first (names are their start times)."""
    d = directory / point_dir
    if not d.is_dir():
        return []
    return sorted((p for p in d.iterdir() if p.suffix == ".pcap" and p.is_file()), key=_order)


def _order(p: Path) -> tuple[str, int]:
    # "20260101T000000-2.pcap" (two in one second) after "20260101T000000.pcap"
    stem, _, n = p.stem.partition("-")
    return stem, int(n) if n.isdigit() else 0
