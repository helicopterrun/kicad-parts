"""routers/board — board-scoped API, a 1:1 FastAPI port of the legacy sidecar GET surface.

Every route is `/api/board/{bid}/…` and resolves to that board's `BoardState` (lazy, pooled).
JSON routes return dicts; render routes return raw bytes with the right media type and 404
when the underlying render is unavailable — the preview must never break the dashboard.
"""
from __future__ import annotations

import re
import shutil

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from kicad_bench import datasheet as dsmod
from kicad_bench.board_state import BoardState

router = APIRouter(prefix="/api/board/{bid}", tags=["board"])

_PNG = "image/png"
_SVG = "image/svg+xml; charset=utf-8"
_PDF = "application/pdf"


def get_state(bid: str, request: Request) -> BoardState:
    entry = request.app.state.registry.get(bid)
    if not entry:
        raise HTTPException(404, f"no such board: {bid}")
    return request.app.state.pool.get(entry)


def _bytes_or_404(data: bytes | None, media: str, what: str) -> Response:
    if not data:
        raise HTTPException(404, what)
    return Response(content=data, media_type=media)


# ---- audit + change signals ----
@router.get("/audit")
def audit(force: bool = False, st: BoardState = Depends(get_state)):
    return st.audit(force)


@router.get("/mtime")
def mtime(st: BoardState = Depends(get_state)):
    return {"mtime": st._mtime()}


@router.get("/tabs")
def tabs(st: BoardState = Depends(get_state)):
    return [{"title": t.title} for t in st.cfg.sidecar_tabs]


# ---- schematic ----
@router.get("/sch.mtime")
def sch_mtime(st: BoardState = Depends(get_state)):
    return {"mtime": st.sch_mtime()}


@router.get("/sch.pdf")
def sch_pdf(st: BoardState = Depends(get_state)):
    return _bytes_or_404(st.sch_pdf(), _PDF, "no schematic preview (no root_sch or render failed)")


# ---- PCB 2D ----
@router.get("/pcb.svg")
def pcb_svg(side: str = "top", st: BoardState = Depends(get_state)):
    side = side if side in ("top", "bottom") else "top"
    return _bytes_or_404(st.pcb_svg(side), _SVG, "no PCB preview (no board or render failed)")


@router.get("/pcb-layer.svg")
def pcb_layer_svg(layer: str = "", color: str = "", st: BoardState = Depends(get_state)):
    if not re.fullmatch(r"[A-Za-z0-9._]+", layer or ""):
        raise HTTPException(400, "bad layer")
    color = color if re.fullmatch(r"[0-9A-Fa-f]{6}", color or "") else None
    return _bytes_or_404(st.pcb_layer_svg(layer, color), _SVG, "layer render failed")


# ---- PCB 3D ----
@router.get("/pcb3d")
def pcb3d(side: str = "top", st: BoardState = Depends(get_state)):
    side = side if side in ("top", "bottom") else "top"
    return st.pcb_3d_state(side)


@router.get("/pcb.png")
def pcb_png(side: str = "top", st: BoardState = Depends(get_state)):
    side = side if side in ("top", "bottom") else "top"
    return _bytes_or_404(st.pcb_png(side), _PNG, "3D render not ready")


# ---- parts ----
@router.get("/parts")
def parts(st: BoardState = Depends(get_state)):
    return st.parts()


@router.get("/part/pins")
def part_pins(slug: str = "", package: str = "", st: BoardState = Depends(get_state)):
    r = st.part_pins(slug, package or None)
    if r is None:
        raise HTTPException(404, "no such ingested datasheet")
    return r


# ---- datasheets ----
@router.get("/datasheets")
def datasheets(st: BoardState = Depends(get_state)):
    pdfs = st.datasheet_list()
    return {"poppler": bool(shutil.which("pdftoppm")),
            "items": [{"i": i, "name": str(dsmod._rel(p, st.cfg.root))}
                      for i, p in enumerate(pdfs)]}


@router.get("/datasheet")
def datasheet(ds: int = -1, st: BoardState = Depends(get_state)):
    got = st.datasheet_meta(ds)
    if not got:
        raise HTTPException(404, "no such datasheet")
    return got[1]


@router.get("/datasheet/search")
def datasheet_search(ds: int = -1, q: str = "", st: BoardState = Depends(get_state)):
    return {"pages": st.datasheet_search(ds, q)}


@router.get("/datasheet.png")
def datasheet_png(ds: int = -1, page: int = 1, dpi: int = 150,
                  st: BoardState = Depends(get_state)):
    return _bytes_or_404(st.datasheet_png(ds, page, dpi), _PNG, "datasheet page not available")


@router.get("/datasheet.pdf")
def datasheet_pdf(ds: int = -1, st: BoardState = Depends(get_state)):
    return _bytes_or_404(st.datasheet_pdf_bytes(ds), _PDF, "no such datasheet")


@router.get("/ds-figure.png")
def ds_figure(slug: str = "", path: str = "", st: BoardState = Depends(get_state)):
    return _bytes_or_404(st.ds_figure(slug, path), _PNG, "figure not rendered on this host")


@router.get("/doc/{i}")
def doc(i: int, st: BoardState = Depends(get_state)):
    try:
        tab = st.cfg.sidecar_tabs[i]
    except (IndexError, ValueError):
        raise HTTPException(404, "no such doc tab")
    if not tab.path.exists():
        raise HTTPException(404, f"guide file missing: {tab.path}")
    return Response(content=tab.path.read_bytes(), media_type="text/html; charset=utf-8")
