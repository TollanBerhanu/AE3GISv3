"""Render a LabPlan as a Kathara lab folder (lab.conf + <machine>.startup).

The output runs with plain ``kathara lstart`` from the extracted folder. It is
intentionally independent of the Kathara Python API so it can be produced
anywhere (tests included).
"""

from __future__ import annotations

import io
import zipfile

from domain import link_conditions
from domain.plan import LabPlan, NodePlan


def render_lab_conf(plan: LabPlan, *, description: str | None = None) -> str:
    lines = [
        f'LAB_DESCRIPTION="{(description or plan.name).replace(chr(34), "")}"',
        'LAB_VERSION="1"',
        "",
    ]
    for node in plan.nodes:
        m = node.machine_name
        for iface in sorted(node.interfaces, key=lambda i: i.index):
            lines.append(f'{m}[{iface.index}]="{iface.collision_domain}"')
        lines.append(f'{m}[image]="{node.image}"')
        for key, value in node.env.items():
            lines.append(f'{m}[env]="{key}={value}"')
        for key, value in node.sysctls.items():
            lines.append(f'{m}[sysctl]="{key}={value}"')
        if node.shell:
            lines.append(f'{m}[shell]="{node.shell}"')
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def render_startup(plan: LabPlan, node: NodePlan) -> str:
    """The boot commands, then the conditions of the node's links. AE3GIS sets
    those from outside the node; here the node needs its own ``tc``."""
    lines = list(node.startup)
    for iface, conditions in plan.conditions_of(node):
        command = " ".join(link_conditions.set_argv(iface, conditions))
        lines.append(f"command -v tc >/dev/null && {command}")
    return "\n".join(lines) + ("\n" if lines else "")


README = """AE3GIS Kathara lab export
=========================

Run from this folder with Kathara installed:

    kathara lstart

lab.conf declares every machine, its image, and which collision domain each
interface attaches to; <machine>.startup holds the boot commands (IP addresses,
routes, bridges, and the delay, loss or bandwidth of its links where the image
has `tc`). Stop with `kathara lclean`.
"""


def build_zip(plan: LabPlan, *, description: str | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("lab.conf", render_lab_conf(plan, description=description))
        for node in plan.nodes:
            if startup := render_startup(plan, node):
                zf.writestr(f"{node.machine_name}.startup", startup)
        zf.writestr("README.txt", README)
    return buf.getvalue()
