"""routers/boards — board registry: list, read/set the active board, add or scaffold one."""
from __future__ import annotations

import subprocess
from pathlib import Path

from fastapi import APIRouter, Body, HTTPException, Request

from kicad_bench import scaffold as kbscaffold
from kicad_bench import template as kbtemplate
from kicad_bench.core import config as cfgmod

from ...core import fsutil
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


@router.post("/github")
def add_product_from_github(request: Request, body: dict = Body(...)):
    """Clone an existing product/board repo into the cockpit workspace and register it."""
    url = str((body or {}).get("url", "")).strip()
    name = str((body or {}).get("name", "")).strip()
    if not (url.startswith("https://") or url.startswith("git@")):
        raise HTTPException(400, "GitHub URL must be https://... or git@...")
    workspace = _workspace()
    workspace.mkdir(parents=True, exist_ok=True)
    dest = workspace / (name or Path(url.removesuffix(".git")).name)
    if not kbscaffold.valid_name(dest.name):
        raise HTTPException(400, f"destination name must be lowercase kebab-case: {dest.name!r}")
    if dest.exists():
        raise HTTPException(409, f"{dest} already exists")
    try:
        subprocess.run(["git", "clone", "--quiet", url, str(dest)], check=True,
                       capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        raise HTTPException(504, "git clone timed out")
    except (OSError, subprocess.CalledProcessError) as ex:
        err = getattr(ex, "stderr", "") or str(ex)
        raise HTTPException(400, err.strip() or "git clone failed")

    reg = request.app.state.registry
    config = dest / cfgmod.CONFIG_NAME
    if config.is_file():
        entry = next((e for e in reg.entries() if e.config_path == str(config.resolve())), None)
        if entry:
            reg.set_active(entry.id)
            return {"product": entry.to_dict(), "active": entry.id, "root": str(dest)}
    try:
        entry = reg.add(str(dest))
    except ValueError as ex:
        raise HTTPException(400, str(ex))
    return {"product": entry.to_dict(), "active": entry.id, "root": str(dest)}


@router.get("/templates")
def list_templates():
    """Available KiCad starter templates for a new product (from the kicad-templates repo)."""
    return {"templates": kbtemplate.list_templates(), "default": kbtemplate.DEFAULT_TEMPLATE}


@router.post("/{bid}/boards")
def add_board_to_product(bid: str, request: Request, body: dict = Body(...)):
    """Add a board to an existing product repo and append its kicad-bench config entry."""
    board = str((body or {}).get("board", "")).strip()
    template = (body or {}).get("template", kbtemplate.DEFAULT_TEMPLATE)
    if template in (None, "", "none"):
        template = None
    if not kbscaffold.valid_name(board):
        raise HTTPException(400, f"board name must be lowercase kebab-case: {board!r}")

    reg = request.app.state.registry
    entry = reg.get(bid)
    if not entry:
        raise HTTPException(404, f"no such product: {bid}")
    cfg_path = Path(entry.config_path)
    root = Path(entry.root)
    try:
        cfg = cfgmod.load(cfg_path)
    except Exception as ex:                         # noqa: BLE001
        raise HTTPException(400, f"could not read kicad-bench config: {ex}")
    if cfg.board(board):
        raise HTTPException(409, f"board already exists: {board}")

    board_dir = root / "hardware" / board
    if board_dir.exists():
        raise HTTPException(409, f"{board_dir} already exists")
    for sub in ("lib", "output"):
        (board_dir / sub).mkdir(parents=True, exist_ok=True)
        (board_dir / sub / ".gitkeep").touch()
    (board_dir / "README.md").write_text(kbscaffold._board_readme(board), encoding="utf-8")

    result = None
    if template:
        try:
            tdir = kbtemplate.resolve_template(template)
            result = kbtemplate.instantiate_template(tdir, board_dir, board, validate=True)
        except FileExistsError as ex:
            raise HTTPException(409, str(ex))
        except ValueError as ex:
            raise HTTPException(400, str(ex))

    text = cfg_path.read_text(encoding="utf-8")
    if text and not text.endswith("\n"):
        text += "\n"
    text += (
        "\n[[boards]]\n"
        f'name         = "{board}"\n'
        f'root_sch     = "hardware/{board}/{board}.kicad_sch"\n'
        f'pcb          = "hardware/{board}/{board}.kicad_pcb"\n'
        f'fp_lib_table = "hardware/{board}/fp-lib-table"\n'
    )
    fsutil.atomic_write_text(cfg_path, text)

    new_entry = next(
        (e for e in reg.entries() if e.config_path == str(cfg_path.resolve()) and e.board == board),
        None,
    )
    if new_entry:
        reg.set_active(new_entry.id)
    return {
        "board": board,
        "root": str(board_dir),
        "instantiated": result,
        "active": new_entry.id if new_entry else bid,
    }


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
