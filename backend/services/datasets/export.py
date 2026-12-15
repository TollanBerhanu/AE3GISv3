"""A dataset bundle as a zip, streamed (never held in memory or on disk).

The bundle is a build's files (README, manifest, labels, each group's tables
under ``groups/<group>/``) plus, when asked, the recording's pcap chunks
(``pcaps/<group>/<point>/``) and its ledger under ``recording/``; or one
group's share of it. ``zipfile``
writes to an unseekable sink here (data descriptors, zip64), so each chunk
goes out as soon as it is compressed: a gigabyte of pcaps costs a megabyte of
memory. Text compresses; pcaps are stored as they are, Parquet is already
compressed.
"""

from __future__ import annotations

import io
import zipfile
from collections.abc import Iterator
from pathlib import Path

CHUNK = 1 << 20
COMPRESSED = {".csv", ".json", ".md", ".ndjson", ".txt"}


class _Sink(io.RawIOBase):
    def __init__(self) -> None:
        self.chunks: list[bytes] = []

    def writable(self) -> bool:
        return True

    def write(self, b) -> int:  # type: ignore[override]
        self.chunks.append(bytes(b))
        return len(b)

    def drain(self) -> Iterator[bytes]:
        chunks, self.chunks = self.chunks, []
        yield from chunks


def entries(
    build_dir: Path,
    rec_dir: Path,
    point_dirs: list[str],
    *,
    top: str,
    group: str | None = None,
    recording: bool = True,
) -> list[tuple[str, Path]]:
    """(name in the zip, file) for a bundle; ``top`` is its folder name.

    The build's files (every group's tables, or only ``group``'s folder with
    the shared README, manifest and labels), the pcap chunks under each of
    ``point_dirs`` (``pcaps/<group>/<point>``, relative to the recording) and,
    with ``recording``, the ledger, recipe and addresses."""
    out: list[tuple[str, Path]] = []
    if build_dir.is_dir():
        for path in sorted(build_dir.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(build_dir)
            if rel.parts[0].startswith(".") or rel.as_posix() == "result.json":
                continue
            if group is not None and rel.parts[0] == "groups" and rel.parts[1:2] != (group,):
                continue
            out.append((f"{top}/{rel.as_posix()}", path))
    for d in point_dirs:
        folder = rec_dir / d
        if not folder.is_dir():
            continue
        for path in sorted(folder.iterdir()):
            if path.is_file() and path.suffix == ".pcap":
                out.append((f"{top}/{d}/{path.name}", path))
    if recording:
        for name in ("ledger.ndjson", "recipe.json", "addresses.json"):
            path = rec_dir / name
            if path.is_file():
                out.append((f"{top}/recording/{name}", path))
    return out


def stream_zip(files: list[tuple[str, Path]]) -> Iterator[bytes]:
    sink = _Sink()
    with zipfile.ZipFile(sink, "w", allowZip64=True) as zf:
        for arcname, path in files:
            info = zipfile.ZipInfo.from_file(path, arcname)
            info.compress_type = (
                zipfile.ZIP_DEFLATED if path.suffix in COMPRESSED else zipfile.ZIP_STORED
            )
            with path.open("rb") as src, zf.open(info, "w", force_zip64=True) as dst:
                while chunk := src.read(CHUNK):
                    dst.write(chunk)
                    yield from sink.drain()
            yield from sink.drain()
    yield from sink.drain()
