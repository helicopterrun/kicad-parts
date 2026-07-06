"""routers/boards — board registry: list, read/set the active board, add or scaffold one."""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Body, HTTPException, Request

from kicad_bench import scaffold as kbscaffold
from kicad_bench import template as kbtemplate

from ..registry import _workspace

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


@router.get("/templates")
def list_templates():
    """Available KiCad starter templates for a new product (from the kicad-templates repo)."""
    return {"templates": kbtemplate.list_templates(), "default": kbtemplate.DEFAULT_TEMPLATE}


@router.post("/scaffold")
def scaffold_product(request: Request, body: dict = Body(...)):
    """Create a brand-new product monorepo in the workspace, instantiating a real KiCad
    project per board from the selected template, then register + activate it.

    body: {product, boards: [...]?, template?}. `template` defaults to the house default;
    pass null/"none" for a tree-only scaffold. Creates NEW files only — never touches an
    existing product dir (409 if it exists)."""
    product = str((body or {}).get("product", "")).strip()
    boards = [str(b).strip() for b in ((body or {}).get("boards") or []) if str(b).strip()]
    boards = boards or ["main-board"]
    template = (body or {}).get("template", kbtemplate.DEFAULT_TEMPLATE)
    if template in (None, "", "none"):
        template = None

    if not kbscaffold.valid_name(product):
        raise HTTPException(400, f"product name must be lowercase kebab-case: {product!r}")
    for b in boards:
        if not kbscaffold.valid_name(b):
            raise HTTPException(400, f"board name must be lowercase kebab-case: {b!r}")
    if len(set(boards)) != len(boards):
        raise HTTPException(400, "duplicate board names")

    workspace = _workspace()
    try:
        root, results = kbscaffold.scaffold_product_full(
            workspace, product, boards, template=template)
    except FileExistsError:
        raise HTTPException(409, f"{workspace / product} already exists")
    except ValueError as ex:                       # bad/unknown template
        raise HTTPException(400, str(ex))
    kbscaffold._git_init(root)                      # make it a repo + initial commit

    reg = request.app.state.registry
    cfg_path = str((root / "kicad-bench.toml").resolve())
    entry = next((e for e in reg.entries() if e.config_path == cfg_path), None)
    if entry:
        reg.set_active(entry.id)
    return {
        "product": product, "root": str(root), "boards": boards, "template": template,
        "instantiated": results,
        "board": entry.to_dict() if entry else None,
        "active": entry.id if entry else None,
    }
