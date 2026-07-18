"""routers/stage — the `kb stage` job queue and the release readiness gate.

Ported from the kb-cockpit PR (kicad-bench #17) with one deliberate change: POST /stage/run
drains on a background thread (StageRunner) instead of blocking the request for up to 600s
per job; the client polls GET /stage while `running`. Release uses the same peek/check
shape. The actual `kb release-freeze` stays a terminal action — the cockpit only reports.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from kicad_bench import stage as kbstage
from kicad_bench.board_state import BoardState

from .board import get_state

router = APIRouter(prefix="/api/board/{bid}", tags=["stage"])


class StageJob(BaseModel):
    label: str = Field(min_length=1, max_length=120)
    command: list[str] = Field(min_length=1, max_length=64)


def _key(request: Request) -> str:
    return str(request.path_params["bid"])


def _status(request: Request, st: BoardState) -> dict:
    sp = kbstage.paths_from_config(st.cfg)
    return {
        "open": kbstage.project_open(sp),
        "locks": kbstage.locks_present(sp),
        "jobs": kbstage.queued_jobs(sp),
        "hooks": kbstage.hooks_list(sp),
        "last_run": kbstage._load_last_run(sp),
        "running": request.app.state.stage_runner.is_running(_key(request)),
    }


@router.get("/stage")
def stage_get(request: Request, st: BoardState = Depends(get_state)):
    """Peek at the stage queue — never blocks, never runs anything."""
    return _status(request, st)


@router.post("/stage/jobs")
def stage_add(request: Request, job: StageJob, st: BoardState = Depends(get_state)):
    sp = kbstage.paths_from_config(st.cfg)
    path = kbstage.add_job(sp, job.label, job.command)
    return {"created": path.name, **_status(request, st)}


@router.delete("/stage/jobs")
def stage_clear(request: Request, st: BoardState = Depends(get_state)):
    sp = kbstage.paths_from_config(st.cfg)
    return {"cleared": kbstage.clear_queue(sp), **_status(request, st)}


@router.post("/stage/run")
def stage_run(request: Request, st: BoardState = Depends(get_state)):
    """Drain the queue on a background thread; poll GET /stage until running clears."""
    sp = kbstage.paths_from_config(st.cfg)
    request.app.state.stage_runner.run(_key(request), sp)
    return {"status": "running", **_status(request, st)}


# ---- release readiness ----
@router.get("/release")
def release_get(request: Request, st: BoardState = Depends(get_state)):
    return request.app.state.release_checker.peek(_key(request))


@router.post("/release/check")
def release_check(request: Request, st: BoardState = Depends(get_state)):
    return request.app.state.release_checker.check(_key(request), st)
