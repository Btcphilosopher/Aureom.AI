from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from nexus.core.context import Actor
from nexus.core.db import get_db
from nexus.modules.dashboard import service
from nexus.platform.iam.deps import require

router = APIRouter(prefix="/api/v1/dashboard", tags=["Dashboard"])


@router.get("/executive", summary="Executive dashboard aggregates over the caller's visible records")
def executive(db: Session = Depends(get_db), actor: Actor = Depends(require("dashboard.view"))) -> dict[str, Any]:
    return service.executive(db, actor)
