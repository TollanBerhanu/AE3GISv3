"""Keep what a node holds on Docker volumes when its container is committed.

An image can declare volumes (``VOLUME`` in its Dockerfile): each container then
gets a volume of its own at that path, outside the container's filesystem, and
``docker commit`` leaves it out. PostgreSQL keeps its databases on one; Kathará's
images declare ``/shared`` and ``/hosthome``.

``commit_with_volumes`` puts the volumes' files into the image, *at the volumes'
paths*. Nothing is needed to bring them back: Docker fills a new container's empty
volume from what its image has at that path, owners and modes included, before
the image's own start-up runs. A database image then finds its data and skips
its first-time set-up.

Details that matter:

- One pause covers the commit and the copy, so filesystem and volumes are from the
  same instant: what a database would find after a power cut, which it is built
  to recover from.
- A layer can only be written at a volume's path through a container that does not
  mount the volume. That is a helper container, created from the commit and never
  started, with a tmpfs declared there: a tmpfs is mounted only at start, so an
  archive put in before that lands in the helper's own filesystem. ``_landed``
  checks that it did; a save fails rather than lose data quietly.
- A node resumed from such an image has the older copy in a lower layer. The new
  one replaces the directory, or files deleted since would come back.
"""

from __future__ import annotations

import contextlib
import hashlib
import posixpath
import tarfile
from collections.abc import Iterator
from itertools import chain
from typing import Any


def volume_paths(attrs: dict[str, Any]) -> list[str]:
    """Where an inspected container has volumes (not host directories) mounted,
    parents first."""
    mounts = attrs.get("Mounts") or []
    return sorted({m["Destination"] for m in mounts if m.get("Type") == "volume"})


def _replacing(name: str, archive: Iterator[bytes]) -> Iterator[bytes]:
    """``archive`` (a tar of the directory ``name``) so that it replaces a directory
    already there: extracting a file over a directory removes the directory."""
    return chain([tarfile.TarInfo(name).tobuf()], archive)


def _hashed(archive: Iterator[bytes], digest: Any) -> Iterator[bytes]:
    for chunk in archive:
        digest.update(chunk)
        yield chunk


def _landed(client: Any, helper: str, path: str, sent: bytes) -> bool:
    # By last component: the path itself may lead through a symlink (/var/run).
    name = "/" + posixpath.basename(path)
    if any(c["Path"].endswith(name) for c in client.api.diff(helper) or []):
        return True
    # Files that did not change since the node was resumed are no difference to the
    # image it came from. Then read them back: they must be what was sent.
    archive, _stat = client.api.get_archive(helper, path)
    there = hashlib.sha256()
    for chunk in archive:
        there.update(chunk)
    return there.digest() == sent


def remove_image(client: Any, ref: str) -> None:
    """Remove a snapshot image, best effort, also when a later one builds on it.

    Docker then only takes the tag off. Its older image store removes the rest along
    with the later image; the containerd one never does, so ask by id as well, unless
    the image has another name (a submitted lab and the topology it was opened as):
    by id, Docker would remove that too."""
    with contextlib.suppress(Exception):
        image_id = client.images.get(ref).id
        client.images.remove(ref)
        if not client.images.get(image_id).tags:
            client.images.remove(image_id)


def commit_with_volumes(
    client: Any,
    container: Any,
    volumes: list[str],
    *,
    repository: str,
    tag: str,
    conf: dict[str, Any],
    helper_name: str,
) -> None:
    """Commit ``container`` as ``repository:tag`` with the files of ``volumes`` in it.

    A running container is paused meanwhile and goes on afterwards, also when this
    fails. A sweep finds a leftover helper by its name: a label would end up in the
    image, and so on every node that resumes from it.
    """
    api = client.api
    # Tagged in the same repository, so a save cut short leaves nothing unswept.
    base = f"{repository}:{tag}.tmp"
    helper = None
    sent = {path: hashlib.sha256() for path in volumes}
    try:
        running = container.status == "running"
        if running:
            container.pause()
        try:
            container.commit(repository=repository, tag=f"{tag}.tmp", conf=conf, pause=False)
            helper = api.create_container(
                base,
                name=helper_name,
                host_config=api.create_host_config(tmpfs=dict.fromkeys(volumes, "")),
            )["Id"]
            for path in volumes:
                archive, _stat = api.get_archive(container.id, path)
                parent, name = posixpath.split(path)
                api.put_archive(helper, parent, _replacing(name, _hashed(archive, sent[path])))
        finally:
            if running:
                container.unpause()
        if lost := [p for p in volumes if not _landed(client, helper, p, sent[p].digest())]:
            raise RuntimeError(f"Docker did not keep the files of {', '.join(lost)}")
        api.commit(helper, repository=repository, tag=tag, conf=conf)
    finally:
        if helper:
            with contextlib.suppress(Exception):
                api.remove_container(helper, v=True, force=True)
        remove_image(client, base)
