"""routers/feedback - global cockpit bug/feature reports."""
from __future__ import annotations

from fastapi import APIRouter, Body

from .. import feedback

router = APIRouter(prefix="/api/feedback", tags=["feedback"])


@router.post("")
@router.post("/", include_in_schema=False)
def create_feedback(body: dict = Body(default={})):
    return feedback.create_report(body)
