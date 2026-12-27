"""Saving a node keeps the files on its Docker volumes (engine/docker_volumes.py)."""

from __future__ import annotations

import asyncio
import io
import json
import subprocess
import tarfile
from types import SimpleNamespace

import pytest
from docker.errors import NotFound

from domain.saved_state import EMPTY_VOLUMES_SCRIPT
from engine.base import EngineState
from engine.kathara.engine import KatharaEngine

REPO = "ae3gis.local/snapshot/abc"
DATA = "/var/lib/postgresql"
VOLUMES_LABEL = "io.ae3gis.snapshot.volumes"


def _tar(name: str, files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        top = tarfile.TarInfo(name)
        top.type = tarfile.DIRTYPE
        tar.addfile(top)
        for path, content in files.items():
            info = tarfile.TarInfo(f"{name}/{path}")
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))
    return buf.getvalue()


class FakeDocker:
    """One node; ``log`` is what was asked of the daemon, in order."""

    def __init__(self, volumes: list[str], *, empty=(), labels=None, state="running") -> None:
        self.api = self.images = self.containers = self.networks = self
        self.log: list[str] = []
        self.conf: dict = {}
        self.archives: dict[str, bytes] = {}
        self.lands = True
        self.unchanged = False  # the image already holds the same files
        self.fail_copy = False
        self.labels = labels or {}
        self.empty = empty
        self.id, self.status = "node", state
        self.attrs = {
            "Image": "sha256:img",
            "Mounts": [{"Type": "volume", "Destination": v} for v in volumes]
            + [{"Type": "bind", "Destination": "/hosthome"}],
        }

    # the node
    def get(self, ref):
        return self if ref == "node" else SimpleNamespace(id=f"id of {ref}", tags=[])

    def exec_run(self, cmd, **_):
        self.log.append("finish" if len(cmd) == 3 else "prepare")
        return SimpleNamespace(output="".join(f"{v}\n" for v in self.empty).encode())

    def pause(self):
        self.log.append("pause")

    def unpause(self):
        self.log.append("unpause")

    # the daemon
    def containers_list(self, **kw):
        if "name" in kw["filters"]:
            return [{"Id": "leftover"}]
        return [{"Id": "node", "Labels": {"name": "db"}, "State": self.status}]

    def __call__(self, **kw):  # client.api.containers(...)
        return self.containers_list(**kw)

    def inspect_image(self, _):
        return {"Config": {"Cmd": ["postgres"], "Labels": self.labels}}

    def commit(self, container=None, *, repository, tag, conf, pause=None):
        self.log.append(f"commit {tag}" + (" pausing" if pause else ""))
        self.conf = conf

    def create_host_config(self, **kw):
        return kw

    def create_container(self, image, *, name, host_config):
        self.log.append(f"create from {image.rpartition(':')[2]}")
        self.helper, self.tmpfs = name, host_config["tmpfs"]
        return {"Id": "helper"}

    def get_archive(self, cid, path):
        if cid == "helper":  # without the entry that replaced the directory
            return iter([self.archives[path.rsplit("/", 1)[0]][512:] if self.lands else b"old"]), {}
        assert cid == "node"
        if self.fail_copy:
            raise RuntimeError("disk full")
        return iter([_tar(path.rsplit("/", 1)[1], {"PG_VERSION": b"19"})]), {}

    def put_archive(self, cid, path, data):
        assert cid == "helper"
        self.log.append(f"copy to {path}")
        self.archives[path] = b"".join(data)

    def diff(self, _):
        shown = self.lands and not self.unchanged
        return [{"Path": v, "Kind": 0} for v in self.tmpfs] if shown else None

    def remove_container(self, cid, *, v, force):
        assert v, "its volumes would stay behind"
        self.log.append(f"remove {cid}")

    def remove(self, ref):
        self.log.append(f"remove image {ref.replace(REPO, '')}")

    def list(self, **_):
        return []


@pytest.fixture
def save(monkeypatch):
    def _save(docker: FakeDocker) -> dict[str, str]:
        engine = KatharaEngine()
        monkeypatch.setattr(engine, "_docker", lambda: docker)
        state = EngineState(engine="kathara", lab_name="lab", lab_hash="h", nodes={"n": "db"})
        return asyncio.run(engine.snapshot_nodes(state, REPO, "t1", lambda _: None))

    return _save


def test_a_volumes_files_go_into_the_image_in_one_pause(save):
    docker = FakeDocker([DATA])
    assert save(docker) == {"n": f"{REPO}:db-t1"}
    assert docker.log == [
        "prepare",
        "pause",
        "commit db-t1.tmp",
        "create from db-t1.tmp",
        "copy to /var/lib",
        "unpause",
        "commit db-t1",
        "remove helper",
        "remove image :db-t1.tmp",
        "remove image id of :db-t1.tmp",
        "finish",
    ]
    assert docker.tmpfs == {DATA: ""}
    assert json.loads(docker.conf["Labels"][VOLUMES_LABEL]) == [DATA]
    assert docker.helper == "ae3gis-save-h-db-t1"


def test_the_copy_replaces_an_older_one(save):
    docker = FakeDocker([DATA])
    save(docker)
    with tarfile.open(fileobj=io.BytesIO(docker.archives["/var/lib"])) as tar:
        members = [(m.name, m.isdir()) for m in tar.getmembers()]
    # A file over the directory first: Docker removes the directory for it.
    assert members == [
        ("postgresql", False),
        ("postgresql", True),
        ("postgresql/PG_VERSION", False),
    ]


def test_nodes_with_empty_volumes_are_committed_as_they_are(save):
    docker = FakeDocker(["/hosthome", "/shared"], empty=["/hosthome", "/shared"])
    save(docker)
    assert docker.log == ["prepare", "commit db-t1 pausing", "finish"]
    assert VOLUMES_LABEL not in docker.conf["Labels"]


def test_a_volume_emptied_since_it_was_resumed_is_saved_empty(save):
    # Its image holds files there, which would come back otherwise.
    docker = FakeDocker(
        ["/hosthome", "/shared"],
        empty=["/hosthome", "/shared"],
        labels={VOLUMES_LABEL: '["/shared"]'},
    )
    save(docker)
    assert docker.tmpfs == {"/shared": ""} and "copy to /" in docker.log


def test_files_unchanged_since_the_node_was_resumed_are_saved_again(save):
    # Docker reports no difference then, which must not read as files lost.
    docker = FakeDocker([DATA], labels={VOLUMES_LABEL: json.dumps([DATA])})
    docker.unchanged = True
    assert save(docker) == {"n": f"{REPO}:db-t1"}
    assert "commit db-t1" in docker.log


def test_a_stopped_node_is_saved_without_pausing(save):
    docker = FakeDocker([DATA], state="exited")
    save(docker)
    assert docker.log[:3] == ["commit db-t1.tmp", "create from db-t1.tmp", "copy to /var/lib"]
    assert not {"pause", "unpause", "prepare", "finish"} & set(docker.log)


@pytest.mark.parametrize("broken", ["copy", "landing"])
def test_a_copy_that_fails_fails_the_save_and_the_node_goes_on(save, broken):
    docker = FakeDocker([DATA])
    docker.fail_copy = broken == "copy"
    docker.lands = broken != "landing"
    with pytest.raises(RuntimeError, match="disk full|did not keep the files of " + DATA):
        save(docker)
    assert "commit db-t1" not in docker.log  # nothing to resume from by mistake
    assert "unpause" in docker.log and docker.log[-1] == "finish"
    assert {"remove helper", "remove image :db-t1.tmp"} <= set(docker.log)


def test_purge_takes_volumes_and_what_an_interrupted_save_left(monkeypatch):
    docker = FakeDocker([DATA])
    engine = KatharaEngine()
    monkeypatch.setattr(engine, "_docker", lambda: docker)
    monkeypatch.setattr(engine, "_remove_sidecars_sync", lambda _: 0)
    asyncio.run(engine.purge("h"))
    assert docker.log == ["remove node", "remove leftover"]


def test_a_lab_goes_on_after_the_backend_died_during_its_save(monkeypatch):
    docker = FakeDocker([DATA], state="paused")
    docker.labels, docker.name = {"name": "db"}, "db"
    engine = KatharaEngine()
    monkeypatch.setattr(engine, "_docker", lambda: docker)
    state = EngineState(engine="kathara", lab_name="lab", lab_hash="h", nodes={"db": "db"})
    assert asyncio.run(engine.end_interrupted_save(state)) == 1
    assert docker.log == ["remove leftover", "unpause", "finish"]
    # Nothing was paused: at most its pid files were still aside.
    docker.log, docker.status = [], "running"
    assert asyncio.run(engine.end_interrupted_save(state)) == 0
    assert docker.log == ["remove leftover", "finish"]


def test_only_volumes_seen_to_be_empty_count_as_empty(tmp_path):
    for name in ("empty", "hidden", "full dir"):
        (tmp_path / name).mkdir()
    (tmp_path / "hidden" / ".x").touch()
    (tmp_path / "full dir" / "x").touch()
    paths = [str(tmp_path / n) for n in ("empty", "hidden", "full dir", "missing")]
    out = subprocess.run(
        ["sh", "-c", EMPTY_VOLUMES_SCRIPT, "sh", *paths], capture_output=True, text=True
    )
    assert out.returncode == 0 and out.stdout.splitlines() == [str(tmp_path / "empty")]


def test_images_going_while_they_are_looked_up_do_not_matter(monkeypatch):
    # Another lab's save removes its own images at any moment.
    class Images:
        def images(self):
            return [
                {"Id": "a", "RepoTags": ["httpd:alpine"]},
                {"Id": "b", "RepoTags": [f"{REPO}:db-t1.tmp"]},
                {"Id": "c", "RepoTags": None},
            ]

        def get(self, image_id):
            if image_id != "a":
                raise NotFound("No such image")
            return SimpleNamespace(id="a", labels={}, attrs={"Architecture": "arm64"})

    engine = KatharaEngine()
    monkeypatch.setattr(engine, "_docker", lambda: SimpleNamespace(api=Images(), images=Images()))
    out = asyncio.run(engine.inspect_images(["httpd:alpine", f"{REPO}:db-t1.tmp", "missing"]))
    assert out["httpd:alpine"].arch == "arm64"
    assert out[f"{REPO}:db-t1.tmp"] is None and out["missing"] is None
