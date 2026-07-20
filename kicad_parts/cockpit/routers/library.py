"""routers/library — the global parts library, a 1:1 port of the kp-web GET+POST surface
under /api/lib/*. Mutating POSTs serialize under the singleton's reentrant lock and bump its
version (drives the library SSE). Lets the cockpit own the catalog/house-library writes so the
standalone `kp web` process can be retired.
"""
from __future__ import annotations

import os

from fastapi import APIRouter, Body, HTTPException, Request, Response

from ... import index, catalog, scaffold, preview, houselib, libimport, libtable, standard, symmodel
from ...core import paths
from .. import gitinfo
from ...webapp import _discover_projects
from kicad_bench.core import footprints as _fpmod
from kicad_bench import datasheet as dsmod

router = APIRouter(prefix="/api/lib", tags=["library"])
_SVG = "image/svg+xml"


def _state(request: Request):
    return request.app.state.library


def _svg(s: str) -> Response:
    return Response(content=s, media_type=_SVG)


# ── GET ──────────────────────────────────────────────────────────────────────
@router.get("/search")
def search(request: Request, q: str = "", limit: int = 25):
    st = _state(request)
    if not q.strip():
        return {"results": []}
    approved = st.approved_ids()
    hits = index.search(q.strip(), records=st.records(), limit=limit, approved=approved)
    return {"results": [{
        "lib_id": r.lib_id, "name": r.name, "lib": r.lib, "description": r.description,
        "source": r.source, "reference": r.reference, "fp_filters": r.fp_filters,
        "datasheet": r.datasheet, "value": r.value,
        "approved": r.lib_id in approved, "score": round(s, 1),
    } for s, r in hits]}


@router.get("/preview/sym.svg")
def preview_sym(lib_id: str = ""):
    try:
        return _svg(preview.export_sym_svg(lib_id))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, str(e))


@router.get("/preview/fp.svg")
def preview_fp(fp_id: str = ""):
    try:
        return _svg(preview.export_fp_svg(fp_id))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, str(e))


@router.get("/footprints")
def footprints(request: Request):
    q = dict(request.query_params)
    if q.get("for"):
        rec = next((r for r in _state(request).records() if r.lib_id == q["for"]), None)
        filt = rec.fp_filters if rec else ""
        return {"results": preview.suggest_footprints(filt) if filt else [], "from": "ki_fp_filters"}
    return {"results": preview.search_footprints(q.get("q", "")), "from": "search"}


@router.get("/catalog")
def get_catalog():
    rows = catalog.load()
    for r in rows:
        ok, missing = catalog.completeness(r)
        r["ready"], r["missing"] = ok, missing
    return {"rows": rows, "mtime": catalog.mtime()}


@router.get("/catalog/mtime")
def catalog_mtime():
    return {"mtime": catalog.mtime()}


@router.get("/symbol/pins")
def symbol_pins(lib_id: str = ""):
    return {"pins": preview.symbol_pins(lib_id) or []}


@router.get("/symbol/model")
def symbol_model(lib_id: str = ""):
    try:
        return symmodel.load_model(lib_id)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.get("/standard")
def get_standard():
    return {"items": standard.with_coverage()}


@router.get("/projects")
def projects():
    return {"projects": _discover_projects()}


# ── git sync for library assets ───────────────────────────────────────────────
def _library_root() -> os.PathLike:
    return paths.parts_root()


@router.get("/git")
def git_status():
    return gitinfo.status(_library_root())


@router.post("/git/refresh")
def git_refresh():
    return gitinfo.refresh(_library_root())


@router.post("/git/pull")
def git_pull(request: Request):
    result = gitinfo.pull(_library_root())
    if result.get("pulled") and result.get("changed_commits"):
        _state(request).invalidate()
    return result


@router.post("/git/sync-main")
def git_sync_main(request: Request):
    result = gitinfo.sync_main(_library_root())
    if result.get("synced_main") and result.get("main_commits"):
        _state(request).invalidate()
    return result


@router.post("/git/commit")
def git_commit(body: dict = Body(default={})):
    return gitinfo.commit(_library_root(), (body or {}).get("message", ""))


@router.post("/git/push")
def git_push():
    return gitinfo.push(_library_root())


# ── datasheet viewer (parts-library Datasheets/, reusing kicad_bench.datasheet) ──
def _ds_resolve(fileq: str):
    if not fileq:
        return None
    base = os.path.basename(fileq)
    for p in dsmod._datasheet_pdfs(paths.parts_root()):
        if p.name == base or str(p) == fileq:
            return p
    return None


@router.get("/datasheets")
def lib_datasheets():
    pdfs = dsmod._datasheet_pdfs(paths.parts_root())
    return {"files": [{"name": p.name, "path": str(p)} for p in pdfs]}


@router.get("/datasheet/meta")
def lib_ds_meta(file: str = ""):
    import shutil
    if not shutil.which("pdftotext"):
        raise HTTPException(400, "poppler not installed (pdftotext)")
    p = _ds_resolve(file)
    if not p:
        raise HTTPException(404, "datasheet not found")
    pages = dsmod._page_texts(p)
    return {"pages": len(pages), "sections": dsmod._locate_pages(pages)}


@router.get("/datasheet/png")
def lib_ds_png(file: str = "", page: int = 1, dpi: int = 150):
    import shutil
    if not shutil.which("pdftoppm"):
        raise HTTPException(400, "poppler not installed (pdftoppm)")
    p = _ds_resolve(file)
    if not p:
        raise HTTPException(404, "datasheet not found")
    png = dsmod._render(p, max(1, page), dpi, paths.parts_root() / dsmod.CACHE_DIRNAME)
    return Response(content=png.read_bytes(), media_type="image/png")


@router.get("/datasheet/pins")
def lib_ds_pins(file: str = "", package: str = ""):
    import shutil
    if not shutil.which("pdftotext"):
        raise HTTPException(400, "poppler not installed (pdftotext)")
    p = _ds_resolve(file)
    if not p:
        raise HTTPException(404, "datasheet not found")
    root = paths.parts_root()
    pages = dsmod._cached_or_live_pages(root, p)
    loc = dsmod._locate_pages(pages)
    toc = dsmod._toc_pages(loc) | dsmod._leader_toc_pages(pages)
    pinout = [pg for pg in loc.get("pinout", []) if pg not in toc]
    return dsmod.extract_pin_table(pages, pinout, package or None)


# ── POST (mutating — serialize under the library lock, bump version for SSE) ──────
def _mut(request: Request):
    """Context helper: returns the library singleton; callers wrap work in `with st.lock`."""
    return _state(request)


@router.post("/scaffold")
def post_scaffold(request: Request, body: dict = Body(...)):
    st = _mut(request)
    with st.lock:
        r = scaffold.scaffold(body.get("meta") or {}, body.get("pins") or [])
        st.invalidate()
    return {"lib_id": r["lib_id"], "name": r["name"], "pin_count": r["pin_count"],
            "style_issues": r["style_issues"]}


@router.post("/symbol/save")
def post_symbol_save(request: Request, body: dict = Body(...)):
    st = _mut(request)
    with st.lock:
        res = symmodel.save_model(body)
        st.invalidate()
    return res


@router.post("/symbol/clone")
def post_symbol_clone(request: Request, body: dict = Body(...)):
    st = _mut(request)
    with st.lock:
        new_lib = symmodel.clone_to_house(body.get("lib_id", ""), body.get("name"))
        st.invalidate()
    return {"lib_id": new_lib}


@router.post("/footprint/attach")
def post_attach(request: Request, body: dict = Body(...)):
    st = _mut(request)
    with st.lock:
        fp_id = body.get("fp_id", "")
        symbol_lib_id = body.get("symbol_lib_id", "")
        pin_count = int(body.get("pin_count") or 0)
        src = _fpmod.resolve_path(fp_id, {}, _fpmod.system_footprint_dir())
        pad = _fpmod.pad_count(src) if src else 0
        final = fp_id
        if bool(body.get("copy")) and src:
            final = houselib.copy_footprint(fp_id, src)
        if symbol_lib_id.startswith("House:"):
            houselib.set_property(symbol_lib_id.split(":", 1)[1], "Footprint", final)
            st.invalidate()
    return {"fp_id": final, "pad_count": pad, "pin_count": pin_count,
            "match": (pad == pin_count) if pin_count else None}


@router.post("/catalog/save")
def post_catalog_save(request: Request, body: dict = Body(...)):
    st = _mut(request)
    with st.lock:
        row = dict(body.get("row") or {})
        row.pop("ready", None)
        row.pop("missing", None)
        if row.get("lib_id"):
            row.setdefault("symbol_source", "house" if row["lib_id"].startswith("House:") else "stock")
            pc = preview.symbol_pin_count(row["lib_id"])
            if pc is not None:
                row["pin_count"] = str(pc)
            row.setdefault("stage", "workbench")
        else:
            row.setdefault("stage", "wishlist")
        if row.get("fp_id"):
            src = _fpmod.resolve_path(row["fp_id"], {"House": paths.house_pretty()},
                                      _fpmod.system_footprint_dir())
            if src:
                row["pad_count"] = str(_fpmod.pad_count(src))
        rid = catalog.upsert(row)
        st.invalidate()
    return {"ok": True, "id": rid, "stage": (catalog.find(rid) or {}).get("stage")}


@router.post("/catalog/promote")
def post_promote(request: Request, body: dict = Body(...)):
    st = _mut(request)
    with st.lock:
        ok, missing = catalog.promote(body.get("id", ""))
        st.invalidate()
    return {"ok": ok, "missing": missing}


@router.post("/catalog/stage")
def post_stage(request: Request, body: dict = Body(...)):
    st = _mut(request)
    with st.lock:
        ok = catalog.set_stage(body.get("id", ""), body.get("stage", ""))
        st.invalidate()
    if not ok:
        raise HTTPException(404, "no such catalog row")
    return {"ok": ok}


@router.post("/catalog/delete")
def post_delete(request: Request, body: dict = Body(...)):
    st = _mut(request)
    with st.lock:
        ok = catalog.delete(body.get("id", ""))
        st.invalidate()
    return {"ok": ok}


@router.post("/wishlist/add")
def post_wishlist(request: Request, body: dict = Body(...)):
    st = _mut(request)
    with st.lock:
        rid = catalog.upsert({"function": body.get("description", ""), "mpn": body.get("mpn", ""),
                              "lib_id": body.get("lib_id", ""), "fp_id": body.get("fp_id", ""),
                              "stage": "wishlist"})
        st.invalidate()
    return {"ok": True, "id": rid}


@router.post("/standard/add")
def post_standard_add(request: Request, body: dict = Body(...)):
    st = _mut(request)
    with st.lock:
        ok, msg = standard.add_to_wishlist(body.get("id", ""))
        st.invalidate()
    return {"ok": ok, "message": msg}


@router.post("/import")
def post_import_library(request: Request, body: dict = Body(...)):
    st = _mut(request)
    with st.lock:
        try:
            res = libimport.import_library(body.get("source", ""), body.get("name", ""))
        except (ValueError, FileExistsError) as ex:
            raise HTTPException(400, str(ex))
        st.invalidate()
    return res


@router.post("/sync")
def post_sync(request: Request, body: dict = Body(...)):
    with _mut(request).lock:
        changed, msg = catalog.sync_to_project(body.get("id", ""), body.get("project", ""))
    return {"ok": changed, "message": msg}


@router.post("/libtable/register")
def post_register(request: Request, body: dict = Body(...)):
    with _mut(request).lock:
        out = {}
        if body.get("stock"):
            out["stock"] = libtable.init_stock()
        out["house"] = libtable.register_house()
    return {"ok": True, "result": out}


@router.post("/datasheet/upload")
async def post_ds_upload(request: Request, name: str = ""):
    fname = os.path.basename(name) or "upload.pdf"
    if not fname.lower().endswith(".pdf"):
        fname += ".pdf"
    data = await request.body()
    if not data:
        raise HTTPException(400, "empty upload")
    dd = paths.datasheets_dir()
    dd.mkdir(parents=True, exist_ok=True)
    (dd / fname).write_bytes(data)
    return {"ok": True, "name": fname, "path": str(dd / fname)}
