"""Preset topology templates shipped in backend/presets."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from api.deps import get_db
from api.schemas import PresetList, TopologyRecord
from auth import current_identity
from services import presets
from services.accounts import Identity

router = APIRouter(prefix="/api/v1/presets", tags=["presets"])


@router.get("", response_model=PresetList)
def list_presets(identity: Identity = Depends(current_identity)):
    return {"presets": presets.summaries(identity)}


@router.get("/{preset_id}")
def get_preset(preset_id: str, identity: Identity = Depends(current_identity)) -> dict:
    """The preset file; its exercises, which hold the answers, for staff only."""
    return presets.for_caller(presets.read(preset_id), identity)


@router.post("/{preset_id}/load", response_model=TopologyRecord, status_code=201)
def load_preset(
    preset_id: str, db: Session = Depends(get_db), identity: Identity = Depends(current_identity)
):
    """Create a new topology (the caller's) from a preset template; for staff, with
    its exercises."""
    from api.topologies import record_out

    topo, diags = presets.create(db, identity, preset_id)
    return record_out(db, topo, diags)
