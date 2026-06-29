"""routers/boards — board registry: list, read/set the active board, add a new one."""
from __future__ import annotations

from fastapi import APIRouter, Body, HTTPException, Request

router = APIRouter(prefix="/api/boards", tags=["boards"])


@router.get("")
def list_boards(request: Request):
    reg = request.app.state.registry
    entries = reg.entries()
    return {"boards": [e.to_dict() for e in entries], "active": reg.active_id()}


@router.get("/active")
def get_active(request: Request):
    reg = request.app.state.registry
    bid = reg.active_id()
    e = reg.get(bid) if bid else None
    return {"active": bid, "board": e.to_dict() if e else None}


@router.put("/active")
def set_active(request: Request, body: dict = Body(...)):
    bid = (body or {}).get("id", "")
    e = request.app.state.registry.set_active(bid)
    if not e:
        raise HTTPException(404, f"no such board: {bid}")
    return {"active": e.id, "board": e.to_dict()}


@router.post("")
def add_board(request: Request, body: dict = Body(...)):
    repo = (body or {}).get("repo", "").strip()
    if not repo:
        raise HTTPException(400, "missing 'repo' path")
    try:
        e = request.app.state.registry.add(repo)
    except ValueError as ex:
        raise HTTPException(400, str(ex))
    return {"board": e.to_dict(), "active": e.id}
