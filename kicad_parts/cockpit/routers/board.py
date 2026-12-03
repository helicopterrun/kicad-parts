"""routers/board — board-scoped API, a 1:1 FastAPI port of the legacy sidecar GET surface.

Every route is `/api/board/{bid}/…` and resolves to that board's `BoardState` (lazy, pooled).
JSON routes return dicts; render routes return raw bytes with the right media type and 404
when the underlying render is unavailable — the preview must never break the dashboard.
"""
from __future__ import annotations

import os
import re
import shutil
from pathlib import Path
from urllib.parse import urlparse

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response

from kicad_bench import datasheet as dsmod
from kicad_bench.board_state import BoardState

from .. import boardinfo, bomsourcing, gitinfo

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
def audit(st: BoardState = Depends(get_state)):
    """Peek at the last audit WITHOUT running one (on-demand). {status: ready|stale|running|
    error|none}. A page load never spawns kicad-cli — the client calls POST /audit/run."""
    return st.audit_peek()


@router.post("/audit/run")
def audit_run(st: BoardState = Depends(get_state)):
    """Kick off the audit on a background thread (~19s kicad-cli DRC/ERC); returns
    {status:'running'}. The client polls GET /audit until it flips to ready."""
    return st.audit_state(force=True)


@router.get("/review")
def review(st: BoardState = Depends(get_state)):
    """Peek at the last datasheet review (kb review) WITHOUT running one. Hydrates from
    the committed .cockpit/review.json. {status: ready|stale|running|error|none}."""
    return st.review_peek()


@router.post("/review/run")
def review_run(st: BoardState = Depends(get_state)):
    """Kick off the LLM datasheet review on a background thread (minutes; needs
    ANTHROPIC_API_KEY); returns {status:'running'}. Poll GET /review until ready."""
    return st.review_state(force=True)


@router.get("/mtime")
def mtime(st: BoardState = Depends(get_state)):
    return {"mtime": st._mtime()}


# ---- board revision diff (kb board-diff) ----
@router.get("/revisions")
def revisions(n: int = 20, st: BoardState = Depends(get_state)):
    """Commits that actually touched this board file — the Diff tab's revision picker."""
    return {"revisions": st.board_revisions(n)}


@router.get("/diff")
def board_diff(old: str, new: str | None = None, st: BoardState = Depends(get_state)):
    """Structural delta between two revisions: components added/removed/moved, net
    changes, copper counts. `new` omitted compares against the working tree, so
    uncommitted edits show up. Returns {"error": ...} rather than raising."""
    if not old:
        raise HTTPException(400, "old revision is required")
    return st.board_diff(old, new)


@router.get("/diff.svg")
def board_diff_svg(old: str, new: str | None = None, side: str = "top",
                   st: BoardState = Depends(get_state)):
    """Colour-tinted overlay of the two revisions (old red, new blue), cached by blob
    hash. SVG because a flatpak kicad-cli can't export PDF headlessly."""
    return _bytes_or_404(st.board_diff_svg(old, new, side), _SVG,
                         "could not render an overlay for those revisions")


# ---- git sync ----
@router.get("/git")
def git_status(st: BoardState = Depends(get_state)):
    """Fast, network-free sync snapshot for the header (behind = as of last fetch)."""
    return gitinfo.status(st.cfg.root)


@router.post("/git/refresh")
def git_refresh(st: BoardState = Depends(get_state)):
    """`git fetch` then re-report, so 'behind' reflects the real remote."""
    return gitinfo.refresh(st.cfg.root)


@router.post("/git/pull")
def git_pull(st: BoardState = Depends(get_state)):
    """Fast-forward pull; refuses a non-ff / dirty tree instead of merging."""
    return gitinfo.pull(st.cfg.root)


@router.post("/git/sync-main")
def git_sync_main(st: BoardState = Depends(get_state)):
    """Fast-forward local `main` from origin without checking it out — works on a dirty branch."""
    return gitinfo.sync_main(st.cfg.root)


@router.post("/git/commit")
def git_commit(body: dict = Body(default={}), st: BoardState = Depends(get_state)):
    """Stage all + commit the working tree (dashboard-side edits). Local only, no push."""
    return gitinfo.commit(st.cfg.root, (body or {}).get("message", ""))


@router.post("/git/push")
def git_push(st: BoardState = Depends(get_state)):
    """Push the current branch to its upstream (syncs committed dashboard edits to GitHub)."""
    return gitinfo.push(st.cfg.root)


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
    """Parts overview + each part's reference designators, qty, and human label (enriched
    description, else designator-derived type), joined from the BOM on LCSC# (fallback MPN)
    — the inverse of the datasheet facet on the BOM tab."""
    from collections import defaultdict
    data = st.parts()
    by_lcsc, by_mpn = defaultdict(list), defaultdict(list)
    for r in _bom_with_sourcing(st)["rows"]:      # overlaid rows → carry type + sourcing.description
        if r.get("lcsc"):
            by_lcsc[r["lcsc"]].append(r)
        if r.get("mpn"):
            by_mpn[r["mpn"]].append(r)
    out = []
    for p in data["parts"]:                       # build new dicts — never mutate the cache
        matches = by_lcsc.get(p.get("lcsc")) or by_mpn.get(p.get("part")) or []
        refs, qty, seen = [], 0, set()
        for r in matches:
            qty += r.get("qty") or 0
            for d in r.get("designators", []):
                ref = d.get("ref")
                if ref and ref not in seen:
                    seen.add(ref)
                    refs.append(ref)
        m0 = matches[0] if matches else {}
        label = (m0.get("sourcing") or {}).get("description") or m0.get("type") or ""
        out.append({**p, "refs": refs, "qty": qty or len(refs), "type": m0.get("type", ""),
                    "description": label})
    return {**data, "parts": out}


@router.get("/jlc-basic")
def jlc_basic(st: BoardState = Depends(get_state)):
    """The JLCPCB Basic parts catalog grouped by category — a browse-what's-Basic reference
    (board-independent; the tab lives under Sourcing). Cached; first build resolves values."""
    from ...sourcing import jlcbasic   # lazy: optional [sourcing] extra
    return jlcbasic.catalog()


@router.get("/part/pins")
def part_pins(slug: str = "", package: str = "", st: BoardState = Depends(get_state)):
    r = st.part_pins(slug, package or None)
    if r is None:
        raise HTTPException(404, "no such ingested datasheet")
    return r


# ---- BOM: sch⋈pcb⋈bom assembly + value-check + alternates + pin-1 orientation ----
_CSV = "text/csv; charset=utf-8"


def _bom_with_sourcing(st: BoardState) -> dict:
    """The unified component view: CAD-derived BOM (cached) + committed sourcing overlay +
    the datasheet facet joined on LCSC#/MPN from the Parts overview, so every line carries
    assembly + sourcing + datasheet together."""
    data = st.bom()
    rows = bomsourcing.filter_nonassembly(bomsourcing.overlay(data["rows"], st.cfg.root))
    parts = st.parts()["parts"]
    by_lcsc = {p["lcsc"]: p for p in parts if p.get("lcsc")}
    by_mpn = {p["part"]: p for p in parts if p.get("part")}
    from ...sourcing import jlcbasic   # lazy: optional [sourcing] extra
    with_ds = 0
    for r in rows:
        s = r.get("sourcing") or {}
        mpn = s.get("mpn") or r.get("mpn") or ""
        p = by_lcsc.get(r.get("lcsc") or "") or (by_mpn.get(mpn) if mpn else None)
        r["datasheet"] = p.get("datasheet") if p else None
        if r["datasheet"]:
            with_ds += 1
        r["basic"] = jlcbasic.is_basic(mpn, s.get("lcsc") or r.get("lcsc") or "")
    risk = bomsourcing.attach_risk(rows)          # annotates rows + returns counts
    cost = bomsourcing.attach_cost(rows)          # cache-only last-known prices (no network)
    summary = {**bomsourcing.assembly_summary(rows, data["summary"]), **bomsourcing.summarize(rows),
               "with_datasheet": with_ds, "without_datasheet": len(rows) - with_ds,
               "risk": risk, "cost": cost}
    return {"rows": rows, "summary": summary}


@router.get("/bom")
def bom(st: BoardState = Depends(get_state)):
    return _bom_with_sourcing(st)


@router.get("/part/orient.svg")
def orient_svg(ref: str = "", st: BoardState = Depends(get_state)):
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", ref or ""):
        raise HTTPException(400, "bad ref")
    svg = st.orient_svg(ref)
    return _bytes_or_404(svg.encode() if svg else None, _SVG, f"{ref} not placed")


@router.get("/part/image")
def part_image(mpn: str = "", lcsc: str = "", st: BoardState = Depends(get_state)):
    """Locally-cached distributor product photo for a part (by MPN or LCSC#). 404 when the
    part has no photo or can't be resolved — the <img> just stays hidden."""
    from ...sourcing import images   # lazy: optional [sourcing] extra
    res = images.get_image(mpn, lcsc)
    if not res:
        raise HTTPException(404, "no image")
    data, media = res
    return Response(content=data, media_type=media,
                    headers={"Cache-Control": "public, max-age=604800"})


@router.post("/bom/enrich")
def enrich_line(body: dict = Body(default={}), st: BoardState = Depends(get_state)):
    """Enrich a line live and persist its snapshot. Accepts an `mpn`, or an `lcsc` part
    number (the MPN is resolved from it), so a JLC BOM line can be sourced from its LCSC#."""
    group = (body or {}).get("group", "")
    mpn = ((body or {}).get("mpn") or "").strip()
    lcsc = ((body or {}).get("lcsc") or "").strip()
    if not group or not (mpn or lcsc):
        raise HTTPException(400, "group and one of mpn / lcsc are required")
    try:
        result = bomsourcing.enrich_line(st.cfg.root, group, mpn, lcsc)
    except Exception as e:  # noqa: BLE001 — surface credential/API errors to the UI
        raise HTTPException(502, f"enrichment failed: {e}")
    return {"result": result, **_bom_with_sourcing(st)}


@router.post("/bom/promote")
def promote_line(body: dict = Body(default={}), st: BoardState = Depends(get_state)):
    """Promote an alternate to the line's primary part, demoting the current primary into the
    alternates. Body: {group, mpn?, lcsc?}."""
    group = (body or {}).get("group", "")
    mpn = ((body or {}).get("mpn") or "").strip()
    lcsc = ((body or {}).get("lcsc") or "").strip()
    if not group or not (mpn or lcsc):
        raise HTTPException(400, "group and one of mpn / lcsc are required")
    try:
        result = bomsourcing.promote(st.cfg.root, group, mpn, lcsc)
    except Exception as e:  # noqa: BLE001 — surface credential/API errors to the UI
        raise HTTPException(502, f"promote failed: {e}")
    return {"result": result, **_bom_with_sourcing(st)}


@router.post("/bom/apply-supplier")
def apply_supplier(body: dict = Body(default={}), st: BoardState = Depends(get_state)):
    """Apply a BOM-wide preferred supplier to one line: reorder to it if the primary is
    carried there, else promote an alternate that is. Body: {group, supplier}. The client
    loops this over the sourced lines (it enriches to check availability)."""
    group = (body or {}).get("group", "")
    supplier = (body or {}).get("supplier", "")
    if not group or not supplier:
        raise HTTPException(400, "group and supplier are required")
    try:
        result = bomsourcing.apply_supplier(st.cfg.root, group, supplier)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:  # noqa: BLE001 — surface credential/API errors to the UI
        raise HTTPException(502, f"apply-supplier failed: {e}")
    return {"result": result, **_bom_with_sourcing(st)}


@router.post("/bom/search")
def bom_search(body: dict = Body(default={}), st: BoardState = Depends(get_state)):
    """Faceted keyword search for candidate alternates (DigiKey). Body: {q, limit?,
    category_id?, filters?:[{parameter_id, value_id}]}. Returns {candidates, facets}."""
    from ...sourcing import search as searchmod, SourcingError   # lazy: optional [sourcing]
    q = str(body.get("q") or "")
    limit = min(max(int(body.get("limit") or 15), 1), 25)
    cat = body.get("category_id")
    filters = [(f.get("parameter_id"), f.get("value_id")) for f in (body.get("filters") or [])
               if f.get("parameter_id") is not None and f.get("value_id") is not None]
    try:
        return searchmod.search(q, limit=limit, category_id=cat, param_filters=filters or None,
                                match_mpn=str(body.get("match_mpn") or "") or None,
                                value=str(body.get("value") or "") or None,
                                kind=str(body.get("kind") or "") or None)
    except SourcingError as e:
        raise HTTPException(400, str(e))


@router.post("/bom/basic-suggest")
def basic_suggest(body: dict = Body(default={}), st: BoardState = Depends(get_state)):
    """The JLCPCB Basic part matching a value-only line's {value, kind, package}, or
    {match: null}. Resolves Basic candidates' LCSC# values (cached), so call on demand."""
    from ...sourcing import jlcbasic   # lazy: optional [sourcing] extra
    value, kind, package = (str(body.get(k) or "") for k in ("value", "kind", "package"))
    if not (value and kind):
        return {"match": None}
    try:
        return {"match": jlcbasic.basic_match(kind, value, package)}
    except Exception as e:  # noqa: BLE001 — surface API errors to the UI
        raise HTTPException(502, f"basic-match failed: {e}")


@router.post("/bom/preview")
def preview_enrich(body: dict = Body(default={}), st: BoardState = Depends(get_state)):
    """Enrich a candidate part (an alternate) for comparison — live, not persisted. Accepts
    {mpn} or {lcsc}; returns the part + per-distributor offers (stock/price)."""
    mpn = ((body or {}).get("mpn") or "").strip()
    lcsc = ((body or {}).get("lcsc") or "").strip()
    if not (mpn or lcsc):
        raise HTTPException(400, "one of mpn / lcsc is required")
    try:
        return bomsourcing.preview(mpn, lcsc)
    except Exception as e:  # noqa: BLE001 — surface credential/API errors to the UI
        raise HTTPException(502, f"enrichment failed: {e}")


@router.put("/bom/line")
def put_line(body: dict = Body(default={}), st: BoardState = Depends(get_state)):
    """Manually set/override sourcing fields on a line (mpn, lcsc, do_not_substitute, …)."""
    group = (body or {}).get("group", "")
    fields = (body or {}).get("fields") or {}
    if not group or not isinstance(fields, dict):
        raise HTTPException(400, "group and a fields object are required")
    bomsourcing.set_line(st.cfg.root, group, fields)
    return _bom_with_sourcing(st)


@router.put("/bom/alternates")
def put_alternates(body: dict = Body(default={}), st: BoardState = Depends(get_state)):
    key = (body or {}).get("group", "")
    if not key:
        raise HTTPException(400, "missing group key")
    alts = (body or {}).get("alternates") or []
    if not isinstance(alts, list):
        raise HTTPException(400, "alternates must be a list")
    bomsourcing.set_alternates(st.cfg.root, key, alts)
    return _bom_with_sourcing(st)


@router.get("/bom.csv")
def bom_csv(bid: str, st: BoardState = Depends(get_state)):
    fname = re.sub(r"[^A-Za-z0-9._-]+", "_", bid) + "-assembly-bom.csv"
    csv_text = bomsourcing.export_csv(_bom_with_sourcing(st)["rows"])
    return Response(content=csv_text, media_type=_CSV,
                    headers={"Content-Disposition": f'attachment; filename="{fname}"'})


@router.get("/bom/cart.csv")
def bom_cart_csv(bid: str, dist: str = "digikey", boards: int = 1,
                 st: BoardState = Depends(get_state)):
    """A distributor's BOM/cart-upload CSV (DigiKey / Mouser / LCSC), qty scaled by `boards`."""
    dist = (dist or "").lower()
    if dist not in ("digikey", "mouser", "lcsc"):
        raise HTTPException(400, "dist must be digikey, mouser or lcsc")
    boards = min(max(int(boards or 1), 1), 10000)
    csv_text = bomsourcing.cart_csv(_bom_with_sourcing(st)["rows"], dist, boards)
    fname = re.sub(r"[^A-Za-z0-9._-]+", "_", bid) + f"-{dist}-cart.csv"
    return Response(content=csv_text, media_type=_CSV,
                    headers={"Content-Disposition": f'attachment; filename="{fname}"'})


# ---- datasheets ----
def _safe_pdf_name(name: str, fallback: str = "datasheet.pdf") -> str:
    fname = os.path.basename((name or "").strip()) or fallback
    fname = re.sub(r"[^A-Za-z0-9._-]+", "_", fname).strip("._") or fallback
    if not fname.lower().endswith(".pdf"):
        fname += ".pdf"
    return fname


def _clear_datasheet_caches(st: BoardState) -> None:
    with st.lock:
        st._ds_meta.clear()
        st._ds_text.clear()
        st._parts_cache = None
        st._parts_sig_val = None


def _ingest_datasheet(st: BoardState, pdf: Path, source_url: str = "") -> dict:
    try:
        res = dsmod._ingest_one(pdf, st.cfg.root, source_url=source_url, dpi=150, force=True)
        man = res.get("manifest") or {}
        return {"ingested": True, "pages": man.get("page_count", 0),
                "figures": len(man.get("figures") or [])}
    except Exception as e:  # noqa: BLE001 — upload still succeeds; viewer can parse live later.
        return {"ingested": False, "ingest_error": str(e)}


def _store_datasheet(st: BoardState, name: str, data: bytes, source_url: str = "") -> dict:
    if not data:
        raise HTTPException(400, "empty upload")
    if not data.startswith(b"%PDF"):
        raise HTTPException(400, "datasheet must be a PDF")
    dd = st.cfg.root / "Datasheets"
    dd.mkdir(parents=True, exist_ok=True)
    dest = dd / _safe_pdf_name(name)
    dest.write_bytes(data)
    ingest = _ingest_datasheet(st, dest, source_url)
    _clear_datasheet_caches(st)
    return {"ok": True, "name": dsmod._rel(dest, st.cfg.root).as_posix(), "path": str(dest), **ingest}


@router.get("/datasheets")
def datasheets(st: BoardState = Depends(get_state)):
    pdfs = st.datasheet_list()
    return {"poppler": bool(shutil.which("pdftoppm")),
            "items": [{"i": i, "name": dsmod._rel(p, st.cfg.root).as_posix(),
                       "slug": dsmod._slug(p)}     # review findings cite by slug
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


@router.post("/datasheet/upload")
async def datasheet_upload(request: Request, name: str = "", st: BoardState = Depends(get_state)):
    return _store_datasheet(st, name, await request.body())


@router.post("/datasheet/import")
def datasheet_import(body: dict = Body(default={}), st: BoardState = Depends(get_state)):
    url = str((body or {}).get("url") or "").strip()
    if not url:
        raise HTTPException(400, "url is required")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise HTTPException(400, "url must start with http:// or https://")
    name = _safe_pdf_name((body or {}).get("name") or Path(parsed.path).name or "datasheet.pdf")
    dest = st.cfg.root / "Datasheets" / name
    try:
        dsmod._download(url, dest, st.cfg.root)
    except Exception as e:  # noqa: BLE001 — private helper already validates PDF content.
        raise HTTPException(400, f"download failed: {e}")
    ingest = _ingest_datasheet(st, dest, url)
    _clear_datasheet_caches(st)
    return {"ok": True, "name": dsmod._rel(dest, st.cfg.root).as_posix(), "path": str(dest), **ingest}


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


# ---- overview + lifecycle phase (cockpit-side board working surface) ----
def _safe_audit(st: BoardState) -> dict | None:
    """Peek only — the last audit (fresh or stale) if there is one, else None. Overview
    never triggers a run; the user does that from the Run button."""
    try:
        s = st.audit_peek()
        return s if s.get("status") in ("ready", "stale") else None
    except Exception:       # noqa: BLE001 — overview/phase must work even if audit can't run
        return None


def _safe_parts(st: BoardState) -> dict | None:
    try:
        return st.parts()
    except Exception:       # noqa: BLE001
        return None


@router.get("/overview")
def overview(st: BoardState = Depends(get_state)):
    return boardinfo.overview(st.cfg, _safe_audit(st), _safe_parts(st))


@router.get("/phase")
def get_phase(st: BoardState = Depends(get_state)):
    return boardinfo.phase(st.cfg, _safe_audit(st))


@router.put("/phase")
def set_phase(body: dict = Body(default={}), st: BoardState = Depends(get_state)):
    try:
        boardinfo.set_phase(st.cfg, (body or {}).get("phase"))
    except ValueError as e:
        raise HTTPException(400, str(e))
    return boardinfo.phase(st.cfg, _safe_audit(st))


# ---- design docs: merged toml-HTML tabs + auto-discovered markdown ----
@router.get("/docs")
def docs(st: BoardState = Depends(get_state)):
    return {"tabs": boardinfo.doc_tabs(st.cfg)}


@router.get("/doc-md")
def doc_md(name: str = "", st: BoardState = Depends(get_state)):
    try:
        body = boardinfo.render_doc_md(st.cfg, name)
    except ValueError as e:
        raise HTTPException(404, str(e))
    return Response(content=body, media_type="text/html; charset=utf-8")


# ---- working notes ----
@router.get("/notes")
def get_notes(st: BoardState = Depends(get_state)):
    return {"text": boardinfo.read_notes(st.cfg)}


@router.put("/notes")
def put_notes(body: dict = Body(default={}), st: BoardState = Depends(get_state)):
    boardinfo.write_notes(st.cfg, (body or {}).get("text", ""))
    return {"ok": True}


# ---- TODO checklist ----
@router.get("/todos")
def get_todos(st: BoardState = Depends(get_state)):
    return {"todos": boardinfo.read_todos(st.cfg)}


@router.post("/todos")
def add_todo(body: dict = Body(default={}), st: BoardState = Depends(get_state)):
    try:
        return {"todos": boardinfo.add_todo(st.cfg, (body or {}).get("text", ""))}
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.patch("/todos/{tid}")
def patch_todo(tid: int, body: dict = Body(default={}), st: BoardState = Depends(get_state)):
    try:
        return {"todos": boardinfo.set_todo(st.cfg, tid, done=(body or {}).get("done"),
                                            text=(body or {}).get("text"))}
    except ValueError as e:
        raise HTTPException(404, str(e))


@router.delete("/todos/{tid}")
def delete_todo(tid: int, st: BoardState = Depends(get_state)):
    try:
        return {"todos": boardinfo.delete_todo(st.cfg, tid)}
    except ValueError as e:
        raise HTTPException(404, str(e))
