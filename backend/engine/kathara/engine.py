"""KatharaEngine — realises LabPlans via the Kathara Python API.

Deploy/undeploy go through Kathara. Everything that *observes* a lab (status,
container lookup, listing, purge) goes to the Docker daemon directly by the
labels Kathara stamps on its containers (``app=kathara``, ``lab_hash``,
``name``, ``user``). That makes lookups independent of Kathara's per-user
prefix, which is derived from the backend's hostname and therefore changes
whenever the backend container is recreated — the cause of "device not found"
and orphaned labs before this design.

Lookups use Docker's container *summaries* (one API call for any number of
containers); ``containers.list()`` would inspect each container, which at a
few hundred nodes makes every status poll slow and loads the daemon being
measured. Full inspects happen only where needed, in parallel.

All Kathara/Docker calls are blocking and run in a worker thread.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import socket
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any

from docker.errors import NotFound

from domain.images import LABEL_FINGERPRINT
from domain.plan import LabPlan
from domain.saved_state import EMPTY_VOLUMES_SCRIPT, FINISH_SCRIPT, PREPARE_SCRIPT
from engine.base import (
    BuildSpec,
    BuildSupport,
    ContainerRef,
    EngineState,
    HelperSpec,
    ImageInfo,
    LabRef,
    NodeInterface,
    NodeLog,
    NodeRuntimeInfo,
    NodeStatus,
    Progress,
    SidecarInfo,
    SidecarSpec,
    normalize_ref,
)
from engine.docker_build import buildx_available, docker_build
from engine.docker_sidecar import (
    LABEL_JOB,
    LABEL_LAB,
    LABEL_NODE,
    LABEL_OWNER,
    LABEL_PURPOSE,
    DockerExec,
    DockerSidecar,
    sidecar_filters,
    sidecar_labels,
)
from engine.docker_volumes import commit_with_volumes, remove_image, volume_paths
from engine.kathara.lab_builder import build_lab
from engine.kathara.naming import lab_hash as hash_for_name
from engine.kathara.naming import machine_name
from engine.terminal import bridge_terminal

if TYPE_CHECKING:
    from fastapi import WebSocket

log = logging.getLogger(__name__)

_KATHARA_LABEL = "app=kathara"

# A snapshot image's config is its base image's: these keys of it, plus labels
# naming the lab it was saved from and the volumes whose files it holds.
_COMMIT_CONF_KEYS = ("Cmd", "Entrypoint", "Env", "WorkingDir", "User", "ExposedPorts", "Labels")
_LABEL_SNAPSHOT = "io.ae3gis.snapshot.lab_hash"
_LABEL_VOLUMES = "io.ae3gis.snapshot.volumes"
# Names the short-lived containers a save makes: this, the lab hash, the image's tag.
_SAVE_HELPER = "ae3gis-save-"

# Docker reports the daemon's machine; images are built for linux/<arch>.
_ARCH = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}


def _labels(summary: dict[str, Any]) -> dict[str, str]:
    return summary.get("Labels") or {}


def _name(summary: dict[str, Any]) -> str:
    return ((summary.get("Names") or [""])[0] or "").lstrip("/")


def find_data_mount(client: Any, path: str) -> tuple[str, str]:
    """``(source, target)`` sharing ``path`` with a helper container.

    Outside a container (no ``/.dockerenv``) the path is the host's own. Inside
    one, it must sit on one of this container's mounts: the containers that
    mount something at ``path`` or a parent of it are found in one listing (by
    hostname if several), and the helper mounts the same volume or host
    directory at the same place. Of one container's mounts the deepest wins, as
    in the container itself: with the code bound at ``/app`` and the data
    volume at ``/app/data``, files under ``/app/data`` live on the volume."""
    target = os.path.normpath(path)
    if not os.path.exists("/.dockerenv"):
        return target, target

    def covers(dest: str) -> bool:
        dest = os.path.normpath(dest)
        return target == dest or target.startswith(dest.rstrip("/") + "/")

    found: list[tuple[str, dict[str, Any]]] = []
    for c in client.api.containers():
        for m in c.get("Mounts") or []:
            if covers(m.get("Destination") or ""):
                found.append((c["Id"], m))
    if len({cid for cid, _ in found}) > 1:
        me = socket.gethostname()
        hosts = {
            cid: (client.api.inspect_container(cid).get("Config") or {}).get("Hostname")
            for cid in dict.fromkeys(cid for cid, _ in found)
        }
        mine = [(cid, m) for cid, m in found if hosts[cid] == me]
        found = mine or [(cid, m) for cid, m in found if cid == found[0][0]]
    found.sort(key=lambda f: len(os.path.normpath(f[1].get("Destination") or "")), reverse=True)
    if not found:
        raise LookupError(
            f"{target} is not on a Docker volume; set AE3GIS_DATA_MOUNT to the volume "
            "or host directory holding the backend's data"
        )
    _cid, m = found[0]
    source = m.get("Name") if m.get("Type") == "volume" else m.get("Source")
    return str(source), os.path.normpath(m.get("Destination") or target)


def _map_state(raw: str) -> str:
    raw = (raw or "").lower()
    if raw == "running":
        return "running"
    if raw == "paused":
        return "paused"
    return "stopped"


def _local_image_checks(manager: Any) -> None:
    """Make Kathara check a lab's images locally only.

    Before a deploy Kathara asks each image's registry for a newer version.
    AE3GIS has already made sure every image is present (the deploy's
    ``images`` step), and a locally built ``ae3gis.local/…`` ref has no
    registry: on Docker's containerd image store, where such images carry a
    digest, each lookup fails only after ~15 s, per image, per deploy.
    ``_check_and_pull(ref, pull=False)`` keeps Kathara's presence and
    architecture checks without the lookup. Kathara's ``DockerImage`` has
    ``__slots__``, so the instance moves to a subclass instead of taking an
    attribute. Left alone if Kathara's internals change shape.
    """
    images = getattr(getattr(manager, "manager", None), "docker_image", None)
    if images is None or not hasattr(images, "_check_and_pull"):
        return
    base = type(images)
    if getattr(base, "_ae3gis_local_checks", False):
        return

    class LocalChecks(base):  # type: ignore[misc, valid-type]
        __slots__ = ()
        _ae3gis_local_checks = True

        def check_from_list(self, refs: Any) -> None:
            for ref in refs:
                self._check_and_pull(ref, pull=False)

    with contextlib.suppress(TypeError):
        images.__class__ = LocalChecks


class KatharaEngine:
    name = "kathara"

    def __init__(self, docker_timeout_s: float = 300) -> None:
        # docker-py's default 60 s is too short at scale: listing ~1000
        # containers on the containerd image store took longer and failed a
        # deploy's verify step. Kathara's own client has no timeout at all.
        self.docker_timeout_s = docker_timeout_s

    # ── clients ──
    def _manager(self):
        from Kathara.manager.Kathara import Kathara  # lazy import

        manager = Kathara.get_instance()
        _local_image_checks(manager)
        return manager

    def _docker(self):
        import docker  # lazy import

        return docker.from_env(timeout=self.docker_timeout_s)

    @staticmethod
    def _hash(state: EngineState) -> str:
        return state.lab_hash or hash_for_name(state.lab_name)

    def _summaries(self, labels: list[str] | None = None) -> list[dict[str, Any]]:
        """Container summaries (Id, Names, State, Labels…) in one API call."""
        filters = {"label": labels} if labels else None
        return self._docker().api.containers(all=True, filters=filters)

    def _lab_summaries(self, lab_hash: str) -> list[dict[str, Any]]:
        return self._summaries([_KATHARA_LABEL, f"lab_hash={lab_hash}"])

    def _containers(self, lab_hash: str) -> list[Any]:
        """Full container objects of a lab, inspected in parallel."""
        client = self._docker()
        ids = [c["Id"] for c in self._lab_summaries(lab_hash)]
        if not ids:
            return []

        def get(cid: str) -> Any:
            with contextlib.suppress(Exception):
                return client.containers.get(cid)
            return None

        with ThreadPoolExecutor(max_workers=min(16, len(ids))) as pool:
            return [c for c in pool.map(get, ids) if c is not None]

    # ── protocol ──
    async def is_available(self) -> tuple[bool, str]:
        def _check() -> tuple[bool, str]:
            try:
                self._manager()
                self._docker().ping()
                return True, "kathara ready"
            except Exception as exc:  # pragma: no cover - environment dependent
                return False, f"{type(exc).__name__}: {exc}"

        return await asyncio.to_thread(_check)

    async def deploy(self, plan: LabPlan, on_progress: Progress) -> EngineState:
        def _deploy() -> EngineState:
            from Kathara import utils  # lazy

            lab, name_map = build_lab(plan)
            on_progress(
                f"Starting {len(plan.nodes)} machines and {len(plan.collision_domains)} links"
            )
            self._manager().deploy_lab(lab)
            return EngineState(
                engine=self.name,
                lab_name=plan.name,
                lab_hash=lab.hash,
                user_prefix=utils.get_current_user_name(),
                nodes=name_map,
            )

        state = await asyncio.to_thread(_deploy)
        log.info("Deployed lab %s (%s, %d nodes)", state.lab_name, state.lab_hash, len(plan.nodes))
        return state

    async def destroy(self, state: EngineState) -> None:
        lab_hash = self._hash(state)

        def _destroy() -> None:
            # Sidecars share node network namespaces: remove them first.
            self._remove_sidecars_sync(sidecar_filters(lab_hash=lab_hash))
            # Kathara's own undeploy only sees the current user prefix; the label
            # purge below catches anything it cannot.
            with contextlib.suppress(Exception):
                self._manager().undeploy_lab(lab_hash=lab_hash)
            self._purge_sync(lab_hash)

        await asyncio.to_thread(_destroy)
        log.info("Destroyed lab %s (%s)", state.lab_name, lab_hash)

    async def status(self, state: EngineState) -> list[NodeStatus]:
        lab_hash = self._hash(state)

        def _status() -> list[NodeStatus]:
            by_machine = {_labels(c).get("name", ""): c for c in self._lab_summaries(lab_hash)}
            out: list[NodeStatus] = []
            for node_id, mname in state.nodes.items():
                c = by_machine.get(mname)
                out.append(
                    NodeStatus(
                        node_id=node_id,
                        name=mname,
                        state=_map_state(c.get("State", "")) if c else "stopped",
                    )
                )
            return out

        return await asyncio.to_thread(_status)

    async def resolve_container(self, state: EngineState, node_id: str) -> str:
        lab_hash = self._hash(state)
        mname = state.nodes.get(node_id) or machine_name(node_id)

        def _resolve() -> str:
            for c in self._lab_summaries(lab_hash):
                if _labels(c).get("name") == mname:
                    if c.get("State", "running") not in ("running", "paused"):
                        raise LookupError(
                            f"Device '{mname}' has stopped. Destroy and deploy the lab to bring it back"
                        )
                    return _name(c)
            raise LookupError(f"Device '{mname}' is not running in this lab")

        return await asyncio.to_thread(_resolve)

    async def node_logs(self, state: EngineState, tail: int = 30) -> list[NodeLog]:
        lab_hash = self._hash(state)
        node_for = {m: nid for nid, m in state.nodes.items()}

        def _logs() -> list[NodeLog]:
            out: list[NodeLog] = []
            client = self._docker()
            for summary in self._lab_summaries(lab_hash):
                # "created" containers never ran (a deploy that stopped early);
                # only exited ones have something to say.
                if summary.get("State") not in ("exited", "dead"):
                    continue
                try:
                    c = client.containers.get(summary["Id"])
                except Exception:  # pragma: no cover - removed meanwhile
                    continue
                mname = c.labels.get("name", c.name)
                try:
                    text = c.logs(tail=tail).decode("utf-8", errors="replace")
                except Exception as exc:  # pragma: no cover - environment dependent
                    text = f"(logs unavailable: {exc})"
                out.append(
                    NodeLog(
                        node_id=node_for.get(mname, mname),
                        name=mname,
                        exit_code=(c.attrs.get("State") or {}).get("ExitCode"),
                        log=text,
                    )
                )
            return out

        return await asyncio.to_thread(_logs)

    async def list_labs(self) -> list[LabRef]:
        def _list() -> list[LabRef]:
            groups: dict[str, dict[str, Any]] = {}
            for c in self._summaries([_KATHARA_LABEL]):
                labels = _labels(c)
                h = labels.get("lab_hash", "")
                g = groups.setdefault(
                    h, {"user": labels.get("user", ""), "machines": [], "running": 0}
                )
                g["machines"].append(labels.get("name", _name(c)))
                if c.get("State") == "running":
                    g["running"] += 1
            return [
                LabRef(
                    lab_hash=h,
                    user_prefix=g["user"],
                    machines=sorted(g["machines"]),
                    running=g["running"],
                    total=len(g["machines"]),
                )
                for h, g in groups.items()
            ]

        return await asyncio.to_thread(_list)

    async def purge(self, lab_hash: str) -> None:
        await asyncio.to_thread(self._purge_sync, lab_hash)

    def _remove_save_helpers(self, lab_hash: str) -> None:
        """The containers an interrupted save left behind."""
        client = self._docker()
        for c in client.api.containers(all=True, filters={"name": f"{_SAVE_HELPER}{lab_hash}-"}):
            with contextlib.suppress(Exception):
                client.api.remove_container(c["Id"], v=True, force=True)

    def _purge_sync(self, lab_hash: str) -> None:
        client = self._docker()
        self._remove_sidecars_sync(sidecar_filters(lab_hash=lab_hash))
        for c in self._lab_summaries(lab_hash):
            # v: with the volumes Docker made for it, which nothing else removes.
            with contextlib.suppress(Exception):
                client.api.remove_container(c["Id"], v=True, force=True)
        self._remove_save_helpers(lab_hash)
        # Kathara names its networks kathara_<user>_<cd>_<lab_hash>; labels vary by version.
        for n in client.networks.list():
            labels = n.attrs.get("Labels") or {}
            if labels.get("lab_hash") == lab_hash or (
                n.name.startswith("kathara_") and n.name.endswith(f"_{lab_hash}")
            ):
                with contextlib.suppress(Exception):
                    n.remove()

    async def images_present(self, images: list[str]) -> dict[str, bool]:
        found = await self.inspect_images(images)
        return {i: found.get(i) is not None for i in images}

    async def inspect_images(self, refs: list[str]) -> dict[str, ImageInfo | None]:
        def _inspect() -> dict[str, ImageInfo | None]:
            client = self._docker()
            # Summaries: ``images.list`` inspects every image on the host, and fails
            # when one goes meanwhile (another lab's save makes and removes some).
            ids = {t: s["Id"] for s in client.api.images() for t in s.get("RepoTags") or []}
            out: dict[str, ImageInfo | None] = {}
            for ref in refs:
                img = None
                if image_id := ids.get(normalize_ref(ref)):
                    with contextlib.suppress(NotFound):
                        img = client.images.get(image_id)
                out[ref] = (
                    ImageInfo(
                        ref=ref,
                        id=img.id,
                        labels=dict(img.labels or {}),
                        created=img.attrs.get("Created"),
                        size=img.attrs.get("Size"),
                        arch=img.attrs.get("Architecture"),
                    )
                    if img is not None
                    else None
                )
            return out

        return await asyncio.to_thread(_inspect)

    async def build_support(self) -> BuildSupport:
        def _arch() -> str:
            raw = str(self._docker().info().get("Architecture", ""))
            return _ARCH.get(raw, raw or "unknown")

        try:
            platform = f"linux/{await asyncio.to_thread(_arch)}"
        except Exception as exc:  # pragma: no cover - environment dependent
            return BuildSupport(False, f"Docker is not reachable: {exc}", "unknown")
        ok, detail = await buildx_available()
        return BuildSupport(ok, detail, platform)

    async def build_image(self, spec: BuildSpec, on_line: Progress) -> None:
        await docker_build(spec, on_line)

    async def pull_image(
        self, image: str, on_progress: Progress, platform: str | None = None
    ) -> None:
        def _pull() -> None:
            repo, _, tag = image.partition(":")
            last = ""
            for line in self._docker().api.pull(
                repo, tag=tag or "latest", stream=True, decode=True, platform=platform
            ):
                status = line.get("status", "")
                if status and status != last and not status.startswith("Pulling fs layer"):
                    last = status
                    on_progress(f"{image}: {status}")

        await asyncio.to_thread(_pull)

    # ── saved state ──
    async def snapshot_nodes(
        self, state: EngineState, repository: str, tag_suffix: str, on_progress: Progress
    ) -> dict[str, str]:
        lab_hash = self._hash(state)

        def _snapshot() -> dict[str, str]:
            client = self._docker()
            by_machine = {_labels(c).get("name", ""): c for c in self._lab_summaries(lab_hash)}
            todo = [(nid, m, by_machine[m]) for nid, m in state.nodes.items() if m in by_machine]

            def one(item: tuple[str, str, dict[str, Any]]) -> tuple[str, str]:
                nid, mname, summary = item
                c = client.containers.get(summary["Id"])
                # Frozen with its class: saving needs it to run for a moment.
                frozen = c.status == "paused"
                if frozen:
                    c.unpause()
                    c.reload()
                volumes = volume_paths(c.attrs)
                empty: set[str] = set()
                if c.status == "running":
                    with contextlib.suppress(Exception):
                        script = f"{PREPARE_SCRIPT}; {EMPTY_VOLUMES_SCRIPT}"
                        res = c.exec_run(["sh", "-c", script, "sh", *volumes], stderr=False)
                        empty = set((res.output or b"").decode(errors="replace").splitlines())
                # Keep the image's own config, not the container's (Kathara's
                # runtime env and command must not become the next deploy's).
                conf = (client.api.inspect_image(c.attrs["Image"]).get("Config")) or {}
                keep = {k: conf[k] for k in _COMMIT_CONF_KEYS if conf.get(k) is not None}
                keep["Labels"] = {**(conf.get("Labels") or {}), _LABEL_SNAPSHOT: lab_hash}
                # Empty volumes need no saving (most nodes have two), unless the image
                # this node resumed from would fill them again.
                held = set(json.loads(keep["Labels"].get(_LABEL_VOLUMES) or "[]"))
                volumes = [v for v in volumes if v in held or v not in empty]
                tag = f"{mname}-{tag_suffix}"
                try:
                    if volumes:
                        keep["Labels"][_LABEL_VOLUMES] = json.dumps(volumes)
                        commit_with_volumes(
                            client,
                            c,
                            volumes,
                            repository=repository,
                            tag=tag,
                            conf=keep,
                            helper_name=f"{_SAVE_HELPER}{lab_hash}-{tag}",
                        )
                    else:
                        c.commit(repository=repository, tag=tag, conf=keep, pause=True)
                finally:
                    if c.status == "running":
                        with contextlib.suppress(Exception):
                            c.exec_run(["sh", "-c", FINISH_SCRIPT])
                    if frozen:
                        with contextlib.suppress(Exception):
                            c.pause()
                on_progress(f"Saved {mname}")
                return nid, f"{repository}:{tag}"

            done: dict[str, str] = {}
            errors: list[str] = []
            with ThreadPoolExecutor(max_workers=8) as pool:
                for fut in [pool.submit(one, item) for item in todo]:
                    try:
                        nid, ref = fut.result()
                        done[nid] = ref
                    except Exception as exc:
                        errors.append(f"{type(exc).__name__}: {exc}")
            if errors:
                self._remove_images_sync(list(done.values()))
                raise RuntimeError(f"Could not save {len(errors)} node(s): {errors[0]}")
            return done

        return await asyncio.to_thread(_snapshot)

    async def end_interrupted_save(self, state: EngineState) -> int:
        lab_hash = self._hash(state)

        def _end() -> int:
            self._remove_save_helpers(lab_hash)

            def one(c: Any) -> bool:
                paused = c.status == "paused"
                try:
                    if paused:
                        c.unpause()
                    if paused or c.status == "running":
                        c.exec_run(["sh", "-c", FINISH_SCRIPT])
                except Exception as exc:  # the others still go on
                    log.warning("%s may still be paused for a save: %s", c.name, exc)
                    return False
                return paused

            nodes = self._containers(lab_hash)
            with ThreadPoolExecutor(max_workers=8) as pool:
                return sum(pool.map(one, nodes))

        return await asyncio.to_thread(_end)

    async def pause_nodes(self, state: EngineState) -> int:
        return await asyncio.to_thread(self._freeze_sync, self._hash(state), True)

    async def unpause_nodes(self, state: EngineState) -> int:
        return await asyncio.to_thread(self._freeze_sync, self._hash(state), False)

    def _freeze_sync(self, lab_hash: str, freeze: bool) -> int:
        """Nodes only: sidecars and helpers carry no ``app=kathara`` and go on."""
        api = self._docker().api
        wanted = "running" if freeze else "paused"
        ids = [c["Id"] for c in self._lab_summaries(lab_hash) if c.get("State") == wanted]
        if not ids:
            return 0

        def one(cid: str) -> Exception | None:
            try:
                (api.pause if freeze else api.unpause)(cid)
            except Exception as exc:  # the others still follow
                return exc
            return None

        with ThreadPoolExecutor(max_workers=min(16, len(ids))) as pool:
            errors = [e for e in pool.map(one, ids) if e is not None]
        if errors:
            # Stopped or frozen by somebody else meanwhile is what the next look says.
            left = [c for c in self._lab_summaries(lab_hash) if c.get("State") == wanted]
            if left:
                what = "freeze" if freeze else "let go on"
                raise RuntimeError(f"Could not {what} {len(left)} node(s): {errors[0]}")
        return len(ids)

    async def snapshot_refs(self, repository: str) -> list[str]:
        def _list() -> list[str]:
            images = self._docker().images.list(name=repository)
            return sorted(
                {t for img in images for t in img.tags or [] if t.startswith(f"{repository}:")}
            )

        return await asyncio.to_thread(_list)

    async def tag_images(self, tags: dict[str, str]) -> None:
        def _tag() -> None:
            client = self._docker()
            for ref, new in tags.items():
                repository, tag = new.rsplit(":", 1)
                client.images.get(ref).tag(repository, tag)

        await asyncio.to_thread(_tag)

    def _remove_images_sync(self, refs: list[str]) -> None:
        client = self._docker()
        for ref in refs:
            remove_image(client, ref)

    async def remove_images(self, refs: list[str]) -> None:
        if refs:
            await asyncio.to_thread(self._remove_images_sync, refs)

    # ── sidecars ──
    def _node_container(self, state: EngineState, node_id: str) -> Any:
        mname = state.nodes.get(node_id) or machine_name(node_id)
        for c in self._lab_summaries(self._hash(state)):
            if _labels(c).get("name") == mname:
                return self._docker().containers.get(c["Id"])
        raise LookupError(f"Device '{mname}' is not running in this lab")

    async def node_interfaces(self, state: EngineState, node_id: str) -> list[NodeInterface]:
        def _ifaces() -> list[NodeInterface]:
            c = self._node_container(state, node_id)
            out = []
            for net in (c.attrs.get("NetworkSettings") or {}).get("Networks", {}).values():
                opts = net.get("DriverOpts") or {}
                if "kathara.iface" in opts:
                    out.append(
                        NodeInterface(
                            name=f"eth{opts['kathara.iface']}",
                            collision_domain=opts.get("kathara.link", ""),
                        )
                    )
            return sorted(out, key=lambda i: (len(i.name), i.name))

        return await asyncio.to_thread(_ifaces)

    async def start_sidecar(self, state: EngineState, spec: SidecarSpec) -> DockerSidecar:
        lab_hash = self._hash(state)

        def _start() -> DockerSidecar:
            node = self._node_container(state, spec.node_id)
            if node.status != "running":
                raise LookupError(f"Device '{node.labels.get('name')}' is not running")
            return DockerSidecar.start(self._docker(), node, spec, sidecar_labels(spec, lab_hash))

        return await asyncio.to_thread(_start)

    async def open_terminal(
        self, websocket: WebSocket, state: EngineState, node_id: str, container: str
    ) -> None:
        await bridge_terminal(websocket, container)

    async def exec_stream(self, state: EngineState, node_id: str, argv: list[str]) -> DockerExec:
        def _start() -> DockerExec:
            node = self._node_container(state, node_id)
            if node.status != "running":
                raise LookupError(f"Device '{node.labels.get('name')}' is not running")
            return DockerExec.start(self._docker(), node, argv, node_id)

        return await asyncio.to_thread(_start)

    async def exec_output(
        self, state: EngineState, node_id: str, argv: list[str], *, timeout: float = 10.0
    ) -> tuple[int, bytes, bytes]:
        def _run() -> tuple[int, bytes, bytes]:
            node = self._node_container(state, node_id)
            if node.status != "running":
                raise LookupError(f"Device '{node.labels.get('name')}' is not running")
            res = node.exec_run(argv, demux=True)
            out, err = res.output if isinstance(res.output, tuple) else (res.output, None)
            return int(res.exit_code or 0), out or b"", err or b""

        return await asyncio.wait_for(asyncio.to_thread(_run), timeout + 2.0)

    async def exec_detached(
        self, state: EngineState, commands: list[tuple[str, list[str]]], *, parallel: int = 16
    ) -> list[str | None]:
        if not commands:
            return []

        def _run() -> list[str | None]:
            # One listing resolves every node; the execs start on a pool of our
            # own, so a thousand of them never queue on the app's executor.
            ids = {
                _labels(c).get("name"): c["Id"]
                for c in self._lab_summaries(self._hash(state))
                if c.get("State") == "running"
            }
            api = self._docker().api

            def one(cmd: tuple[str, list[str]]) -> str | None:
                node_id, argv = cmd
                cid = ids.get(state.nodes.get(node_id) or machine_name(node_id))
                if cid is None:
                    return f"Device '{node_id}' is not running"
                try:
                    exec_id = api.exec_create(cid, argv, stdout=False, stderr=False)["Id"]
                    api.exec_start(exec_id, detach=True)
                except Exception as exc:  # the node went away, the daemon refused
                    return str(exc)
                return None

            with ThreadPoolExecutor(max_workers=max(1, min(parallel, len(commands)))) as pool:
                return list(pool.map(one, commands))

        return await asyncio.to_thread(_run)

    async def data_mount(self, path: str) -> tuple[str, str]:
        def _find() -> tuple[str, str]:
            return find_data_mount(self._docker(), path)

        return await asyncio.to_thread(_find)

    async def list_sidecars(
        self, *, lab_hash: str | None = None, owner: str | None = None
    ) -> list[SidecarInfo]:
        def _list() -> list[SidecarInfo]:
            flt = sidecar_filters(lab_hash=lab_hash, owner=owner)
            return [
                SidecarInfo(
                    name=_name(c),
                    node_id=_labels(c).get(LABEL_NODE, ""),
                    job_id=_labels(c).get(LABEL_JOB, ""),
                    purpose=_labels(c).get(LABEL_PURPOSE, ""),
                    lab_hash=_labels(c).get(LABEL_LAB, ""),
                    owner=_labels(c).get(LABEL_OWNER, ""),
                    status=c.get("State", ""),
                )
                for c in self._summaries(flt)
            ]

        return await asyncio.to_thread(_list)

    def _remove_sidecars_sync(self, labels: list[str]) -> int:
        removed = 0
        client = self._docker()
        for c in self._summaries(labels):
            with contextlib.suppress(Exception):
                client.api.remove_container(c["Id"], v=True, force=True)
                removed += 1
        return removed

    async def remove_sidecars(
        self, *, lab_hash: str | None = None, job_id: str | None = None, owner: str | None = None
    ) -> int:
        if not (lab_hash or job_id or owner):
            raise ValueError("remove_sidecars needs a filter")
        flt = sidecar_filters(lab_hash=lab_hash, job_id=job_id, owner=owner)
        return await asyncio.to_thread(self._remove_sidecars_sync, flt)

    # ── helpers ──
    async def start_helper(self, spec: HelperSpec) -> DockerSidecar:
        return await asyncio.to_thread(DockerSidecar.start_helper, self._docker(), spec)

    async def node_pids(self, state: EngineState) -> dict[str, int]:
        lab_hash = self._hash(state)
        node_for = {m: nid for nid, m in state.nodes.items()}

        def _pids() -> dict[str, int]:
            api = self._docker().api
            running = [
                (node_for[_labels(c).get("name", "")], c["Id"])
                for c in self._lab_summaries(lab_hash)
                if c.get("State") == "running" and _labels(c).get("name", "") in node_for
            ]
            if not running:
                return {}

            def pid(item: tuple[str, str]) -> tuple[str, int]:
                for _ in range(2):  # a busy daemon can fail one inspect
                    with contextlib.suppress(Exception):
                        return item[0], int(api.inspect_container(item[1])["State"]["Pid"] or 0)
                return item[0], 0

            with ThreadPoolExecutor(max_workers=min(16, len(running))) as pool:
                return {nid: p for nid, p in pool.map(pid, running) if p > 0}

        return await asyncio.to_thread(_pids)

    async def list_containers(self) -> list[ContainerRef]:
        def _list() -> list[ContainerRef]:
            return [
                ContainerRef(
                    id=c["Id"], name=_name(c), status=c.get("State", ""), labels=_labels(c)
                )
                for c in self._summaries()
            ]

        return await asyncio.to_thread(_list)

    async def node_runtime_info(self, state: EngineState) -> list[NodeRuntimeInfo]:
        lab_hash = self._hash(state)
        node_for = {m: nid for nid, m in state.nodes.items()}

        def _info() -> list[NodeRuntimeInfo]:
            client = self._docker()
            images: dict[str, Any] = {}
            out = []
            for c in self._containers(lab_hash):
                image_id = c.attrs.get("Image", "")
                if image_id not in images:
                    try:
                        images[image_id] = client.images.get(image_id)
                    except Exception:
                        images[image_id] = None
                img = images[image_id]
                host = c.attrs.get("HostConfig") or {}
                mname = c.labels.get("name", c.name)
                out.append(
                    NodeRuntimeInfo(
                        node_id=node_for.get(mname, mname),
                        machine=mname,
                        container=c.name,
                        image_ref=(c.attrs.get("Config") or {}).get("Image", ""),
                        image_id=image_id,
                        fingerprint=(img.labels or {}).get(LABEL_FINGERPRINT) if img else None,
                        arch=img.attrs.get("Architecture") if img else None,
                        nano_cpus=host.get("NanoCpus") or None,
                        mem_limit=host.get("Memory") or None,
                        cpuset=host.get("CpusetCpus") or None,
                    )
                )
            return sorted(out, key=lambda i: i.node_id)

        return await asyncio.to_thread(_info)

    async def environment(self) -> dict[str, Any]:
        def _env() -> dict[str, Any]:
            from Kathara.setting.Setting import Setting
            from Kathara.version import CURRENT_VERSION

            client = self._docker()
            info = client.info()
            version = client.version()
            plugin_name = Setting.get_instance().network_plugin
            arch = _ARCH.get(str(info.get("Architecture", "")), info.get("Architecture"))
            plugin: dict[str, Any] = {"name": plugin_name}
            with contextlib.suppress(Exception):
                p = client.plugins.get(f"{plugin_name}:{arch}")
                plugin.update(id=p.id, enabled=p.enabled, reference=p.attrs.get("PluginReference"))
            return {
                "engine": self.name,
                "kathara": {"version": CURRENT_VERSION, "network_plugin": plugin},
                "docker": {
                    "server_version": version.get("Version"),
                    "api_version": version.get("ApiVersion"),
                    "os": info.get("OperatingSystem"),
                    "os_type": info.get("OSType"),
                    "kernel": info.get("KernelVersion"),
                    "arch": info.get("Architecture"),
                    "ncpu": info.get("NCPU"),
                    "mem_total": info.get("MemTotal"),
                    "cgroup_version": info.get("CgroupVersion"),
                    "cgroup_driver": info.get("CgroupDriver"),
                    "storage_driver": info.get("Driver"),
                    "default_runtime": info.get("DefaultRuntime"),
                    "name": info.get("Name"),
                },
            }

        return await asyncio.to_thread(_env)
