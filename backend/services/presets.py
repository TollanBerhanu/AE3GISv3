"""The topologies shipped in ``backend/presets``, each a JSON file: ``name``,
``description``, ``topology`` and, optionally, ``exercises`` (the format the editor
exports), ``guide`` (a page for the instructor in this repository) and ``order`` (its
place in the list; the others follow by name). Exercises hold the answers, so they only ever reach staff: a student who
starts from a preset gets its network and tutorials."""

from __future__ import annotations

import copy
import json
import logging
from typing import TYPE_CHECKING, Any

from sqlalchemy.orm import Session

from api.errors import NotFound
from api.schemas import ExerciseIn
from config import BASE_DIR
from services import exercises, topologies

if TYPE_CHECKING:
    from db.models import Topology
    from domain.validation import Diagnostic
    from services.accounts import Identity

log = logging.getLogger(__name__)

PRESETS_DIR = BASE_DIR / "presets"
REPOSITORY = "https://github.com/UoIShieldLabs/AE3GISv3"
# Hold answers, or tell how it all ends.
STAFF_ONLY = frozenset({"exercises", "guide"})


def read(preset_id: str) -> dict[str, Any]:
    """The whole file, answers and all."""
    path = (PRESETS_DIR / f"{preset_id}.json").resolve()
    if path.parent != PRESETS_DIR.resolve() or not path.is_file():
        raise NotFound("Preset")
    return json.loads(path.read_text())


def for_caller(preset: dict[str, Any], identity: Identity) -> dict[str, Any]:
    return preset if identity.is_staff else {k: v for k, v in preset.items() if k not in STAFF_ONLY}


def summaries(identity: Identity) -> list[dict[str, Any]]:
    found = []
    for f in sorted(PRESETS_DIR.glob("*.json")) if PRESETS_DIR.exists() else []:
        try:
            preset = for_caller(json.loads(f.read_text()), identity)
        except (json.JSONDecodeError, OSError):
            log.warning("Skipping invalid preset file: %s", f.name)
            continue
        topo = preset.get("topology") if isinstance(preset.get("topology"), dict) else {}
        guide = preset.get("guide")
        found.append(
            {
                "id": f.stem,
                "name": preset.get("name") or f.stem,
                "description": preset.get("description", ""),
                "scenario_count": len(topo.get("scenarios") or []),
                "site_count": len(topo.get("sites") or []),
                "tutorial_count": len(topo.get("tutorials") or []),
                "exercise_count": len(preset.get("exercises") or []),
                "guide_url": f"{REPOSITORY}/blob/main/{guide}" if guide else None,
                "order": preset.get("order", 100),
            }
        )
    return sorted(found, key=lambda p: (p.pop("order"), p["name"]))


def create(
    db: Session,
    identity: Identity,
    preset_id: str,
    *,
    name: str | None = None,
    description: str | None = None,
) -> tuple[Topology, list[Diagnostic]]:
    """A new topology of the caller's from a preset, for staff with its exercises."""
    preset = for_caller(read(preset_id), identity)
    data = copy.deepcopy(preset.get("topology") or {})
    name = name or preset.get("name") or preset_id
    data["name"] = name
    if description:
        data["description"] = description
    bodies = [ExerciseIn(**ex).model_dump() for ex in preset.get("exercises") or []]
    topo, diags = topologies.create(db, name=name, data=data, owner_id=identity.owner_id)
    for body in bodies:
        exercises.create(db, topo, body, limit=len(bodies))
    return topo, diags
