"""Checking a group's filters before recording.

A capture filter (BPF) is compiled by libpcap itself (``pcap_compile`` on a
dead Ethernet handle, through ``ctypes``): what tcpdump would accept. A
Wireshark display filter is checked by ``tshark`` against an empty capture.
Where a tool is missing (a development machine), the verdict says it was not
checked rather than guessing.

A group's structured filter (protocols, peers, ports, raw text) is compiled
the way a recording will (``domain.datasets.groups.compile_filter``), against
the topology's addresses, so the editor shows the exact filter.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import shutil
import subprocess
import tempfile
from functools import cache
from pathlib import Path
from typing import Any

from domain.datasets import groups as groups_mod
from domain.datasets.addressing import AddressBook, address_map
from domain.datasets.recipe import RecipeError, capture_groups
from domain.pcap import global_header
from domain.topology import iter_containers

DLT_EN10MB = 1
NETMASK_UNKNOWN = 0xFFFFFFFF


class _Program(ctypes.Structure):
    _fields_ = [("bf_len", ctypes.c_uint), ("bf_insns", ctypes.c_void_p)]


@cache
def _libpcap() -> Any:
    name = ctypes.util.find_library("pcap")
    if not name:
        return None
    try:
        lib = ctypes.CDLL(name)
    except OSError:
        return None
    lib.pcap_open_dead.restype = ctypes.c_void_p
    lib.pcap_open_dead.argtypes = [ctypes.c_int, ctypes.c_int]
    lib.pcap_compile.restype = ctypes.c_int
    lib.pcap_compile.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(_Program),
        ctypes.c_char_p,
        ctypes.c_int,
        ctypes.c_uint32,
    ]
    lib.pcap_geterr.restype = ctypes.c_char_p
    lib.pcap_geterr.argtypes = [ctypes.c_void_p]
    lib.pcap_freecode.argtypes = [ctypes.POINTER(_Program)]
    lib.pcap_close.argtypes = [ctypes.c_void_p]
    return lib


def check_bpf(expr: str) -> dict[str, Any]:
    if not expr.strip():
        return {"ok": True, "checked": True, "error": ""}
    lib = _libpcap()
    if lib is None:
        return {"ok": True, "checked": False, "error": ""}
    handle = lib.pcap_open_dead(DLT_EN10MB, 262144)
    prog = _Program()
    try:
        if lib.pcap_compile(handle, ctypes.byref(prog), expr.encode(), 1, NETMASK_UNKNOWN) != 0:
            err = (lib.pcap_geterr(handle) or b"invalid filter").decode("utf-8", "replace")
            return {"ok": False, "checked": True, "error": err}
        lib.pcap_freecode(ctypes.byref(prog))
        return {"ok": True, "checked": True, "error": ""}
    finally:
        lib.pcap_close(handle)


def check_display(expr: str, timeout: float = 15.0) -> dict[str, Any]:
    if not expr.strip():
        return {"ok": True, "checked": True, "error": ""}
    tshark = shutil.which("tshark")
    if tshark is None:
        return {"ok": True, "checked": False, "error": ""}
    with tempfile.TemporaryDirectory() as d:
        empty = Path(d) / "empty.pcap"
        empty.write_bytes(global_header())
        try:
            proc = subprocess.run(
                [tshark, "-n", "-r", str(empty), "-Y", expr],
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            return {"ok": True, "checked": False, "error": ""}
    if proc.returncode == 0:
        return {"ok": True, "checked": True, "error": ""}
    lines = [x.strip() for x in (proc.stderr or proc.stdout).splitlines() if x.strip()]
    msg = next((x for x in lines if "filter" in x.lower() or "expected" in x.lower()), None)
    return {"ok": False, "checked": True, "error": (msg or (lines[0] if lines else "invalid"))}


def compile_group(
    raw: dict[str, Any], group_id: str, data: dict[str, Any], links: list[dict[str, Any]]
) -> dict[str, Any]:
    """A group's filter as the recording would compile it: ``{bpf, direction}``
    or ``{error}``."""
    devs = groups_mod.devices(data)
    try:
        groups = capture_groups(raw, data, devs)
    except RecipeError as exc:
        return {"error": str(exc)}
    g = next((x for x in groups if x["id"] == group_id), None)
    if g is None:
        return {"error": f"No group {group_id!r}"}
    nodes = {str(c.get("id")): str(c.get("name") or "") for _, _, c in iter_containers(data)}
    book = AddressBook(address_map(links, data, nodes))
    try:
        bpf, direction = groups_mod.compile_filter(
            g["filter"],
            book=book,
            group_members={x["id"]: x["members"] for x in groups},
            data=data,
            group_name=g["name"],
        )
    except groups_mod.GroupError as exc:
        return {"error": str(exc)}
    return {"bpf": bpf, "direction": direction}
