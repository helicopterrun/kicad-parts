"""webapp.py — the local parts-library web app (`kp web`).

Clones the kicad-bench sidecar's stdlib pattern (ThreadingHTTPServer + a closure-built
BaseHTTPRequestHandler + a lock-guarded _State), but adds POST handlers because this tool
*writes*: scaffold a symbol, attach a footprint, save/promote a catalog part, sync to a
project, register libraries, upload a datasheet. Read-modify-write is serialized under one
lock; every file write is atomic (see core.fsutil).

The UI is a single-page tabbed app (Board / Build / Standard) + a slide-in detail drawer,
vanilla JS in the PAGE string below — no framework, no build step.
"""
from __future__ import annotations

import http.server
import json
import os
import shutil
import threading
import urllib.parse
from pathlib import Path

from . import index, catalog, scaffold, preview, houselib, libtable, standard
from .core import paths
from kicad_bench.core import footprints as _fpmod


# ── shared state ────────────────────────────────────────────────────────────────
class _State:
    def __init__(self):
        self.lock = threading.RLock()   # reentrant: POST handlers re-enter via invalidate()
        self._records = None

    def records(self):
        with self.lock:
            if self._records is None:
                self._records = index.build()
            return self._records

    def invalidate(self):
        with self.lock:
            self._records = None

    def approved_ids(self) -> set[str]:
        return {r.get("lib_id") for r in catalog.load()
                if r.get("stage") == "library" and r.get("lib_id")}


def _discover_projects() -> list[dict]:
    base = paths.parts_root().parent
    out = []
    try:
        for ap in sorted(base.glob("*/approved_parts.csv")):
            out.append({"name": ap.parent.name, "path": str(ap.parent)})
    except OSError:
        pass
    return out


# ── handler ─────────────────────────────────────────────────────────────────────
def _make_handler(state: _State):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):  # quiet
            pass

        # -- helpers --
        def _send(self, code, body, ctype="application/json"):
            if isinstance(body, (dict, list)):
                body = json.dumps(body).encode()
            elif isinstance(body, str):
                body = body.encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except BrokenPipeError:
                pass

        def _q(self):
            qs = urllib.parse.urlparse(self.path).query
            return {k: v[0] for k, v in urllib.parse.parse_qs(qs).items()}

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length", 0) or 0)
            if not n:
                return {}
            try:
                return json.loads(self.rfile.read(n).decode() or "{}")
            except json.JSONDecodeError:
                return {}

        def _err(self, code, msg):
            self._send(code, {"error": msg})

        # -- GET --
        def do_GET(self):
            path = urllib.parse.urlparse(self.path).path
            q = self._q()
            try:
                if path in ("/", "/index.html"):
                    return self._send(200, PAGE, "text/html; charset=utf-8")
                if path == "/api/search":
                    return self._api_search(q)
                if path == "/preview/sym.svg":
                    return self._preview_sym(q)
                if path == "/preview/fp.svg":
                    return self._preview_fp(q)
                if path == "/api/footprints":
                    return self._api_footprints(q)
                if path == "/api/catalog":
                    rows = catalog.load()
                    for r in rows:
                        ok, missing = catalog.completeness(r)
                        r["ready"], r["missing"] = ok, missing
                    return self._send(200, {"rows": rows, "mtime": catalog.mtime()})
                if path == "/api/catalog/mtime":
                    return self._send(200, {"mtime": catalog.mtime()})
                if path == "/api/symbol/pins":
                    return self._send(200, {"pins": preview.symbol_pins(q.get("lib_id", "")) or []})
                if path == "/api/standard":
                    return self._send(200, {"items": standard.with_coverage()})
                if path == "/api/projects":
                    return self._send(200, {"projects": _discover_projects()})
                if path == "/api/datasheets":
                    return self._api_datasheets()
                if path == "/api/datasheet/meta":
                    return self._ds_meta(q)
                if path == "/api/datasheet/png":
                    return self._ds_png(q)
                return self._err(404, f"no route {path}")
            except Exception as e:  # noqa: BLE001
                return self._err(500, str(e))

        # -- POST --
        def do_POST(self):
            path = urllib.parse.urlparse(self.path).path
            if path == "/api/datasheet/upload":      # raw body, not JSON
                return self._post_datasheet_upload()
            body = self._body()
            try:
                with state.lock:
                    if path == "/api/scaffold":
                        return self._post_scaffold(body)
                    if path == "/api/catalog/delete":
                        return self._post_delete(body)
                    if path == "/api/footprint/attach":
                        return self._post_attach(body)
                    if path == "/api/catalog/save":
                        return self._post_catalog_save(body)
                    if path == "/api/catalog/promote":
                        return self._post_promote(body)
                    if path == "/api/catalog/stage":
                        return self._post_stage(body)
                    if path == "/api/wishlist/add":
                        return self._post_wishlist(body)
                    if path == "/api/standard/add":
                        return self._post_standard_add(body)
                    if path == "/api/sync":
                        return self._post_sync(body)
                    if path == "/api/libtable/register":
                        return self._post_register(body)
                return self._err(404, f"no route {path}")
            except ValueError as e:
                return self._err(400, str(e))
            except Exception as e:  # noqa: BLE001
                return self._err(500, str(e))

        # -- GET impls --
        def _api_search(self, q):
            query = q.get("q", "").strip()
            limit = int(q.get("limit", 25))
            if not query:
                return self._send(200, {"results": []})
            approved = state.approved_ids()
            hits = index.search(query, records=state.records(),
                                limit=limit, approved=approved)
            out = [{
                "lib_id": r.lib_id, "name": r.name, "lib": r.lib,
                "description": r.description, "source": r.source,
                "reference": r.reference, "fp_filters": r.fp_filters,
                "datasheet": r.datasheet, "value": r.value,
                "approved": r.lib_id in approved, "score": round(s, 1),
            } for s, r in hits]
            return self._send(200, {"results": out})

        def _preview_sym(self, q):
            try:
                svg = preview.export_sym_svg(q.get("lib_id", ""))
            except Exception as e:  # noqa: BLE001
                return self._err(400, str(e))
            return self._send(200, svg, "image/svg+xml")

        def _preview_fp(self, q):
            try:
                svg = preview.export_fp_svg(q.get("fp_id", ""))
            except Exception as e:  # noqa: BLE001
                return self._err(400, str(e))
            return self._send(200, svg, "image/svg+xml")

        def _api_footprints(self, q):
            if q.get("for"):
                rec = next((r for r in state.records() if r.lib_id == q["for"]), None)
                filt = rec.fp_filters if rec else ""
                res = preview.suggest_footprints(filt) if filt else []
                return self._send(200, {"results": res, "from": "ki_fp_filters"})
            res = preview.search_footprints(q.get("q", ""))
            return self._send(200, {"results": res, "from": "search"})

        # -- POST impls (already under state.lock) --
        def _post_scaffold(self, body):
            r = scaffold.scaffold(body.get("meta") or {}, body.get("pins") or [])
            state.invalidate()
            return self._send(200, {
                "lib_id": r["lib_id"], "name": r["name"],
                "pin_count": r["pin_count"], "style_issues": r["style_issues"],
            })

        def _post_attach(self, body):
            fp_id = body.get("fp_id", "")
            symbol_lib_id = body.get("symbol_lib_id", "")
            copy = bool(body.get("copy"))
            pin_count = int(body.get("pin_count") or 0)
            src = _fpmod.resolve_path(fp_id, {}, _fpmod.system_footprint_dir())
            pad = _fpmod.pad_count(src) if src else 0
            final = fp_id
            if copy and src:
                final = houselib.copy_footprint(fp_id, src)
            if symbol_lib_id.startswith("House:"):
                houselib.set_property(symbol_lib_id.split(":", 1)[1], "Footprint", final)
                state.invalidate()
            return self._send(200, {
                "fp_id": final, "pad_count": pad, "pin_count": pin_count,
                "match": (pad == pin_count) if pin_count else None,
            })

        def _post_catalog_save(self, body):
            row = dict(body.get("row") or {})
            row.pop("ready", None)
            row.pop("missing", None)
            if row.get("lib_id"):
                row.setdefault("symbol_source",
                               "house" if row["lib_id"].startswith("House:") else "stock")
                pc = preview.symbol_pin_count(row["lib_id"])
                if pc is not None:
                    row["pin_count"] = str(pc)
                row.setdefault("stage", "workbench")     # a symbol is bound
            else:
                row.setdefault("stage", "wishlist")
            if row.get("fp_id"):
                src = _fpmod.resolve_path(row["fp_id"], {"House": paths.house_pretty()},
                                          _fpmod.system_footprint_dir())
                if src:
                    row["pad_count"] = str(_fpmod.pad_count(src))
            rid = catalog.upsert(row)
            state.invalidate()
            return self._send(200, {"ok": True, "id": rid,
                                    "stage": (catalog.find(rid) or {}).get("stage")})

        def _post_promote(self, body):
            ok, missing = catalog.promote(body.get("id", ""))
            state.invalidate()
            return self._send(200, {"ok": ok, "missing": missing})

        def _post_stage(self, body):
            ok = catalog.set_stage(body.get("id", ""), body.get("stage", ""))
            state.invalidate()
            return self._send(200 if ok else 404, {"ok": ok})

        def _post_wishlist(self, body):
            row = {"function": body.get("description", ""), "mpn": body.get("mpn", ""),
                   "lib_id": body.get("lib_id", ""), "fp_id": body.get("fp_id", ""),
                   "stage": "wishlist"}
            rid = catalog.upsert(row)
            state.invalidate()
            return self._send(200, {"ok": True, "id": rid})

        def _post_standard_add(self, body):
            ok, msg = standard.add_to_wishlist(body.get("id", ""))
            state.invalidate()
            return self._send(200, {"ok": ok, "message": msg})

        def _post_sync(self, body):
            changed, msg = catalog.sync_to_project(body.get("id", ""), body.get("project", ""))
            return self._send(200, {"ok": changed, "message": msg})

        def _post_register(self, body):
            out = {}
            if body.get("stock"):
                out["stock"] = libtable.init_stock()
            out["house"] = libtable.register_house()
            return self._send(200, {"ok": True, "result": out})

        def _post_delete(self, body):
            ok = catalog.delete(body.get("id", ""))
            state.invalidate()
            return self._send(200, {"ok": ok})

        # -- datasheet viewer (reuses kicad_bench.datasheet; poppler-guarded) --
        def _api_datasheets(self):
            from kicad_bench import datasheet as dsmod
            pdfs = dsmod._datasheet_pdfs(paths.parts_root())
            return self._send(200, {"files": [{"name": p.name, "path": str(p)} for p in pdfs]})

        def _ds_resolve(self, fileq: str):
            """Resolve a ?file= (name or full path) to a known local PDF — no arbitrary reads."""
            if not fileq:
                return None
            from kicad_bench import datasheet as dsmod
            base = os.path.basename(fileq)
            for p in dsmod._datasheet_pdfs(paths.parts_root()):
                if p.name == base or str(p) == fileq:
                    return p
            return None

        def _ds_meta(self, q):
            if not shutil.which("pdftotext"):
                return self._err(400, "poppler not installed (pdftotext) — PDF preview unavailable")
            p = self._ds_resolve(q.get("file", ""))
            if not p:
                return self._err(404, "datasheet not found")
            from kicad_bench import datasheet as dsmod
            pages = dsmod._page_texts(p)
            return self._send(200, {"pages": len(pages), "sections": dsmod._locate_pages(pages)})

        def _ds_png(self, q):
            if not shutil.which("pdftoppm"):
                return self._err(400, "poppler not installed (pdftoppm) — PDF preview unavailable")
            p = self._ds_resolve(q.get("file", ""))
            if not p:
                return self._err(404, "datasheet not found")
            from kicad_bench import datasheet as dsmod
            page = max(1, int(q.get("page", 1) or 1))
            dpi = int(q.get("dpi", 150) or 150)
            png = dsmod._render(p, page, dpi, paths.parts_root() / dsmod.CACHE_DIRNAME)
            return self._send(200, png.read_bytes(), "image/png")

        def _post_datasheet_upload(self):
            q = self._q()
            name = os.path.basename(q.get("name", "")) or "upload.pdf"
            if not name.lower().endswith(".pdf"):
                name += ".pdf"
            n = int(self.headers.get("Content-Length", 0) or 0)
            data = self.rfile.read(n) if n else b""
            if not data:
                return self._err(400, "empty upload")
            dd = paths.datasheets_dir()
            dd.mkdir(parents=True, exist_ok=True)
            (dd / name).write_bytes(data)
            return self._send(200, {"ok": True, "name": name, "path": str(dd / name)})

    return Handler


def serve(host: str = "127.0.0.1", port: int = 8780) -> int:
    state = _State()
    httpd = http.server.ThreadingHTTPServer((host, port), _make_handler(state))
    print(f"kicad-parts web → http://{host}:{port}   (Ctrl-C to stop)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    return 0


def _run_web(args) -> int:
    return serve(args.host, args.port)


def add_parser(sub):
    p = sub.add_parser("web", help="launch the local parts-library web app")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8780)
    p.set_defaults(func=_run_web)


# ── the single-page UI (tabbed; embedded CSS + vanilla JS; no framework) ─────────
PAGE = r"""<!doctype html>
<html><head><meta charset="utf-8"><title>kicad-parts</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
:root{--bg:#16171a;--panel:#1f2125;--panel2:#26282d;--line:#33363c;--fg:#e6e7e9;
--dim:#9aa0a8;--accent:#5aa9ff;--ok:#46c46a;--warn:#e2b740;--bad:#e2685f}
*{box-sizing:border-box}
body{margin:0;font:14px/1.45 system-ui,Segoe UI,Roboto,sans-serif;background:var(--bg);color:var(--fg)}
header{display:flex;align-items:center;gap:12px;padding:8px 16px;border-bottom:1px solid var(--line);background:var(--panel);position:sticky;top:0;z-index:30}
header h1{font-size:15px;margin:0;font-weight:600}
header .sp{flex:1}
.tabs{display:flex;gap:4px}
.tab{background:transparent;border:1px solid transparent;border-radius:7px;padding:5px 12px;color:var(--dim);cursor:pointer;font:inherit}
.tab:hover{color:var(--fg)}
.tab.active{background:var(--panel2);border-color:var(--line);color:var(--fg);font-weight:600}
.chipx{font-size:12px;color:var(--dim);border:1px solid var(--line);border-radius:12px;padding:2px 10px}
button{font:inherit;background:var(--panel2);color:var(--fg);border:1px solid var(--line);border-radius:6px;padding:6px 11px;cursor:pointer}
button:hover{border-color:var(--accent)}
button.primary{background:var(--accent);color:#08203a;border-color:var(--accent);font-weight:600}
button.ghost{background:transparent}
button:disabled{opacity:.4;cursor:not-allowed}
input,select,textarea{font:inherit;background:#101113;color:var(--fg);border:1px solid var(--line);border-radius:6px;padding:6px 8px;width:100%}
.view{display:none;padding:12px}
.view.active{display:block}
.wrap{display:grid;grid-template-columns:1.05fr 1fr;gap:14px;align-items:start}
.card{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:12px}
.card h2{font-size:12px;text-transform:uppercase;letter-spacing:.06em;color:var(--dim);margin:0 0 10px;display:flex;gap:8px;align-items:center}
.row{display:flex;gap:8px;align-items:center}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:8px}
.muted{color:var(--dim)} .x{font-size:11px} .sp{flex:1}
.res{max-height:52vh;overflow:auto;margin-top:8px}
.hit{padding:7px 8px;border:1px solid transparent;border-radius:7px;cursor:pointer;display:flex;gap:8px;align-items:baseline}
.hit:hover,.hit.sel{border-color:var(--accent);background:var(--panel2)}
.hit .id{font-weight:600;color:var(--accent)}
.hit .d{color:var(--dim);font-size:12px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.tag{font-size:10px;border-radius:6px;padding:1px 6px;border:1px solid var(--line);color:var(--dim)}
.tag.house{color:var(--warn);border-color:var(--warn)} .tag.ok{color:var(--ok);border-color:var(--ok)}
.previmg{display:block;max-width:100%;max-height:240px;background:#fafafa;border-radius:8px;padding:6px;margin-top:6px;cursor:zoom-in}
.slot{border:1px dashed var(--line);border-radius:8px;padding:8px;margin-bottom:8px}
.slot .lab{font-size:11px;color:var(--dim);text-transform:uppercase;letter-spacing:.05em}
label{font-size:11px;color:var(--dim);display:block;margin:6px 0 2px}
.foot{display:flex;gap:8px;flex-wrap:wrap;margin-top:8px;align-items:center}
.note{font-size:12px;padding:6px 8px;border-radius:6px;margin-top:6px}
.note.ok{background:#13301c;color:var(--ok)} .note.bad{background:#321714;color:var(--bad)} .note.warn{background:#2e2710;color:var(--warn)}
table.pins{width:100%;border-collapse:collapse;margin-top:6px} table.pins th,table.pins td{border:1px solid var(--line);padding:3px;font-size:12px}
table.pins input,table.pins select{padding:3px}
.tbl{width:100%;border-collapse:collapse;font-size:12px;margin-top:6px} .tbl td,.tbl th{border-bottom:1px solid var(--line);padding:3px 6px;text-align:left}
.thumbs{display:grid;grid-template-columns:repeat(auto-fill,minmax(96px,1fr));gap:6px;margin-top:6px;max-height:30vh;overflow:auto}
.thumb{border:1px solid var(--line);border-radius:7px;padding:4px;cursor:pointer;background:#fafafa}
.thumb:hover{border-color:var(--accent)} .thumb img{width:100%;height:64px;object-fit:contain} .thumb .tl{font-size:9px;color:#333;text-align:center;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.dspage{display:block;width:100%;border:1px solid var(--line);border-radius:6px;margin-top:6px;cursor:zoom-in;background:#fff}
.bar{display:flex;gap:8px;align-items:center;margin-bottom:10px}
.bar input{max-width:280px} .bar select{max-width:200px;width:auto}
.board3{display:grid;grid-template-columns:1fr 1fr 1fr;gap:12px;align-items:start}
.col{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:10px;min-height:120px}
.col.drop{border-color:var(--accent);box-shadow:0 0 0 2px var(--accent) inset}
.colh{font-size:12px;text-transform:uppercase;letter-spacing:.05em;color:var(--dim);margin-bottom:8px;display:flex;gap:6px;align-items:center}
.cnt{margin-left:auto;background:var(--panel2);border:1px solid var(--line);border-radius:10px;padding:0 7px;font-size:11px}
.cards{display:flex;flex-direction:column;gap:6px;min-height:30px}
.pcard{border:1px solid var(--line);border-radius:7px;padding:7px;background:var(--panel2);cursor:grab}
.pcard:active{cursor:grabbing}
.pcard .t{font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.pcard .sub{color:var(--dim);font-size:11px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;margin-top:2px}
.chips{display:flex;gap:4px;flex-wrap:wrap;margin-top:4px}
.chip{font-size:10px;border-radius:6px;padding:0 6px;border:1px solid var(--line);color:var(--dim)}
.chip.ok{color:var(--ok);border-color:var(--ok)} .chip.bad{color:var(--bad);border-color:var(--bad)}
.pcard .acts{display:flex;gap:4px;margin-top:5px} .pcard .acts button{padding:1px 7px;font-size:12px}
.bulkbar{display:flex;gap:8px;align-items:center;background:var(--panel2);border:1px solid var(--accent);border-radius:8px;padding:6px 10px;margin-bottom:10px}
.cat{max-height:64vh;overflow:auto}
.stdrow{display:flex;gap:8px;align-items:center;padding:4px;border-bottom:1px solid var(--line);font-size:12px}
.stdrow .cov{width:96px;flex:none}
.cov.lib{color:var(--ok)} .cov.pipe{color:var(--warn)} .cov.none{color:var(--dim)}
#scrim{position:fixed;inset:0;background:#0007;z-index:40;display:none}
#drawer{position:fixed;top:0;right:0;height:100vh;width:min(440px,94vw);background:var(--panel);border-left:1px solid var(--line);transform:translateX(100%);transition:transform .18s ease;overflow:auto;padding:14px;z-index:50}
#drawer.open{transform:translateX(0)}
.lab2{font-size:11px;color:var(--dim);text-transform:uppercase;letter-spacing:.05em;margin-top:10px}
.dwfields{font-size:12px;margin-top:8px} .dwfields .f{display:flex;gap:8px;border-bottom:1px solid var(--line);padding:3px 0} .dwfields .k{color:var(--dim);width:96px;flex:none}
dialog{background:var(--panel);color:var(--fg);border:1px solid var(--line);border-radius:10px;width:min(720px,92vw)}
dialog::backdrop{background:#000a}
#lightbox{width:auto;max-width:94vw;padding:6px} #lightbox img{max-width:90vw;max-height:88vh;background:#fff;border-radius:6px}
.toasts{position:fixed;right:14px;bottom:14px;display:flex;flex-direction:column;gap:6px;z-index:60}
.toast{background:var(--panel2);border:1px solid var(--line);border-left-width:3px;border-radius:7px;padding:8px 12px;font-size:13px;box-shadow:0 4px 14px #0006;animation:fade .2s}
.toast.ok{border-left-color:var(--ok)} .toast.bad{border-left-color:var(--bad)} .toast.warn{border-left-color:var(--warn)}
@keyframes fade{from{opacity:0;transform:translateY(6px)}}
</style></head>
<body>
<header>
  <h1>kicad-parts</h1>
  <nav class="tabs">
    <button class="tab active" data-tab="board">Board</button>
    <button class="tab" data-tab="build">Build</button>
    <button class="tab" data-tab="standard">Standard</button>
  </nav>
  <span class="sp"></span>
  <span class="chipx" id="libchip">libraries…</span>
  <button class="ghost x" id="reglibs">Register libs</button>
  <span class="chipx" id="status">ready</span>
</header>

<!-- ── BOARD ── -->
<section class="view active" id="view-board">
  <div class="bar">
    <input id="boardFilter" placeholder="filter cards…">
    <select id="catFilter"><option value="">all categories</option></select>
    <span class="sp"></span>
    <span class="muted x">drag cards between columns · click a card for details · 1/2/3 tabs · / search</span>
  </div>
  <div id="bulkbar" class="bulkbar" style="display:none"></div>
  <div class="board3">
    <div class="col" data-stage="wishlist">
      <div class="colh">Wishlist <span class="muted x">want to build</span><span class="cnt" id="cnt-wishlist">0</span></div>
      <div class="row" style="margin-bottom:8px"><input id="ideaDesc" placeholder="+ add idea"><button class="x" id="addIdea">add</button></div>
      <div class="cards" id="col-wishlist"></div>
    </div>
    <div class="col" data-stage="workbench"><div class="colh">Workbench <span class="muted x">live-edit</span><span class="cnt" id="cnt-workbench">0</span></div><div class="cards" id="col-workbench"></div></div>
    <div class="col" data-stage="library"><div class="colh">Library <span class="muted x">final</span><span class="cnt" id="cnt-library">0</span></div><div class="cards" id="col-library"></div></div>
  </div>
</section>

<!-- ── BUILD ── -->
<section class="view" id="view-build">
  <div id="editBanner" class="note warn" style="display:none"></div>
  <div class="wrap">
    <div class="card">
      <h2>Find a symbol</h2>
      <div class="row"><input id="q" placeholder="describe the part — 'ldo 3.3v sot-223', 'usb-c'"><button id="scaffoldBtn">+ Scaffold</button></div>
      <div class="res" id="results"><div class="muted" style="padding:8px">Type to search 22.7k stock symbols + House. ↑/↓ + Enter to pick.</div></div>
    </div>
    <div class="card">
      <h2>Component being built</h2>
      <div class="slot"><div class="lab">Symbol</div><div id="symSlot" class="muted">— none —</div>
        <img id="symPrev" class="previmg" style="display:none" alt=""><div id="pinList"></div></div>
      <div class="slot"><div class="lab">Footprint</div>
        <div class="row"><div id="fpSlot" class="muted" style="flex:1">— none —</div><button class="x" id="suggestFp">Suggest</button><button class="x" id="searchFp">Search</button></div>
        <div id="fpThumbs" class="thumbs"></div><img id="fpPrev" class="previmg" style="display:none" alt=""><div id="fpCheck"></div></div>
      <div class="slot"><div class="lab">Datasheet</div>
        <div class="row"><input id="m_datasheet" placeholder="URL or filename in Datasheets/"><button class="x" id="dsUpload">Upload</button><button class="x" id="dsView">View</button></div>
        <input type="file" id="dsFile" accept="application/pdf" style="display:none"><div id="dsBuildView"></div></div>
      <div class="slot"><div class="lab">Metadata</div>
        <div class="grid2">
          <div><label>MPN</label><input id="m_mpn"></div>
          <div><label>Manufacturer</label><input id="m_manufacturer"></div>
          <div><label>Value</label><input id="m_value"></div>
          <div><label>Package</label><input id="m_package"></div>
          <div><label>Function / role</label><input id="m_function"></div>
          <div><label>Category</label><input id="m_category"></div>
          <div><label>Keywords</label><input id="m_keywords"></div>
          <div><label>Notes (LCSC C#### here)</label><input id="m_notes"></div>
        </div></div>
      <div class="foot"><button class="primary" id="saveBtn">Save to catalog</button><button class="ghost x" id="clearBuild">Clear</button><span class="muted x" style="flex:1">→ Workbench (or Wishlist if no symbol)</span></div>
      <div id="saveNote"></div>
    </div>
  </div>
</section>

<!-- ── STANDARD ── -->
<section class="view" id="view-standard">
  <div class="card">
    <h2>Standard parts checklist <span class="sp"></span><button class="x" id="seedAll">Seed all missing</button></h2>
    <div id="stdPanel" class="cat">loading…</div>
  </div>
</section>

<aside id="drawer"><div id="drawerBody"></div></aside>
<div id="scrim"></div>

<dialog id="scaffoldDlg">
  <form method="dialog" style="padding:14px">
    <h2 style="margin-top:0">Scaffold a new symbol</h2>
    <div class="grid2">
      <div><label>Name *</label><input id="s_name" placeholder="MY_PART"></div>
      <div><label>Reference prefix</label><input id="s_ref" value="U"></div>
      <div><label>Value</label><input id="s_value"></div>
      <div><label>ki_fp_filters (glob)</label><input id="s_fpf" placeholder="SOT?23*"></div>
    </div>
    <label>Description</label><input id="s_desc">
    <table class="pins" id="pinTable"><thead><tr><th>#</th><th>name</th><th>type</th><th>side</th><th></th></tr></thead><tbody></tbody></table>
    <div class="foot"><button type="button" id="addPin">+ pin</button><span class="sp"></span>
      <button type="button" class="ghost" id="cancelScaffold">Cancel</button><button type="button" class="primary" id="doScaffold">Generate</button></div>
    <div id="scaffoldNote"></div>
  </form>
</dialog>
<dialog id="lightbox"><img id="lbImg" alt=""></dialog>
<div class="toasts" id="toasts"></div>

<script>
const $=id=>document.getElementById(id);
const esc=s=>(s==null?'':String(s)).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const enc=encodeURIComponent;
const ETYPES=["passive","input","output","bidirectional","power_in","power_out","tri_state","open_collector","open_emitter","no_connect","unspecified","free"];
const NEXT={wishlist:'workbench',workbench:'library'},PREV={workbench:'wishlist',library:'workbench'};
let state={symbol:null,fp:null,pinCount:0,editId:null,editRow:null};
let ROWS={},PROJECTS=[],lastCatMtime=null,polling=false,dragging=false,selected=new Set();
const setStatus=t=>$('status').textContent=t;
function toast(m,k){const t=document.createElement('div');t.className='toast '+(k||'ok');t.textContent=m;$('toasts').appendChild(t);setTimeout(()=>t.remove(),3400);}
async function jget(u){const r=await fetch(u);if(!r.ok)throw new Error((await r.json()).error||r.status);return r.json();}
async function jpost(u,b){const r=await fetch(u,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b)});const j=await r.json();if(!r.ok)throw new Error(j.error||r.status);return j;}
function drawerOpen(){return $('drawer').classList.contains('open');}
function uiBusy(){return dragging||drawerOpen()||selected.size>0||$('scaffoldDlg').open||$('lightbox').open||!!state.editId;}
function lbImg(src){$('lbImg').src=src;$('lightbox').showModal();}
$('lightbox').onclick=()=>$('lightbox').close();

// ── tabs ──
function showTab(name){
  document.querySelectorAll('.view').forEach(v=>v.classList.toggle('active',v.id==='view-'+name));
  document.querySelectorAll('.tab').forEach(b=>b.classList.toggle('active',b.dataset.tab===name));
  if(name==='board')loadBoard();
  if(name==='standard')loadStandard();
}
document.querySelectorAll('.tab').forEach(b=>b.onclick=()=>showTab(b.dataset.tab));

// ── search (Build) ──
let searchTimer,curResults=[],activeIdx=-1;
$('q').addEventListener('input',()=>{clearTimeout(searchTimer);searchTimer=setTimeout(runSearch,180);});
$('q').addEventListener('keydown',e=>{
  if(e.key==='ArrowDown'){activeIdx=Math.min(activeIdx+1,curResults.length-1);hilite();e.preventDefault();}
  else if(e.key==='ArrowUp'){activeIdx=Math.max(activeIdx-1,0);hilite();e.preventDefault();}
  else if(e.key==='Enter'&&activeIdx>=0){const r=curResults[activeIdx];selectSymbolById(r.lib_id,r);}
});
async function runSearch(){
  const q=$('q').value.trim();
  if(!q){$('results').innerHTML='<div class="muted" style="padding:8px">Type to search.</div>';curResults=[];return;}
  setStatus('searching…');
  const {results}=await jget('/api/search?q='+enc(q));curResults=results;activeIdx=-1;
  setStatus(results.length+' hits');
  $('results').innerHTML=results.map((r,i)=>{
    const t=r.source==='house'?'<span class="tag house">House</span>':(r.approved?'<span class="tag ok">in lib</span>':'');
    return '<div class="hit" data-i="'+i+'" data-id="'+esc(r.lib_id)+'"><span class="id">'+esc(r.lib_id)+'</span>'+t+'<span class="d">'+esc(r.description)+'</span></div>';
  }).join('')||'<div class="muted" style="padding:8px">no matches — try Scaffold</div>';
  $('results').querySelectorAll('.hit').forEach(el=>el.onclick=()=>{activeIdx=+el.dataset.i;selectSymbolById(el.dataset.id,curResults[activeIdx]);});
}
function hilite(){const hits=$('results').querySelectorAll('.hit');hits.forEach((h,i)=>h.classList.toggle('sel',i===activeIdx));if(hits[activeIdx])hits[activeIdx].scrollIntoView({block:'nearest'});}
function selectSymbolById(id,rec){
  $('results').querySelectorAll('.hit').forEach(h=>h.classList.toggle('sel',h.dataset.id===id));
  state.symbol={lib_id:id,fp_filters:rec?rec.fp_filters:''};
  $('symSlot').innerHTML='<b class="id" style="color:var(--accent)">'+esc(id)+'</b>';
  if(rec){if(rec.datasheet)$('m_datasheet').value=rec.datasheet;if(rec.value&&!$('m_value').value)$('m_value').value=rec.value;}
  showSymPreview(id);
}
function showSymPreview(id){const p=$('symPrev');p.src='/preview/sym.svg?lib_id='+enc(id);p.style.display='block';p.onclick=()=>lbImg(p.src);loadPins(id,$('pinList'));}
async function loadPins(id,host){
  host.innerHTML='';
  try{const {pins}=await jget('/api/symbol/pins?lib_id='+enc(id));
    if(!pins.length)return;
    host.innerHTML='<table class="tbl"><tr><th>#</th><th>name</th><th>type</th></tr>'+pins.map(p=>'<tr><td>'+esc(p.number)+'</td><td>'+esc(p.name)+'</td><td>'+esc(p.etype)+'</td></tr>').join('')+'</table>';
  }catch(e){}
}

// ── footprints (Build) ──
$('suggestFp').onclick=async()=>{if(!state.symbol)return toast('select a symbol first','warn');const {results,from}=await jget('/api/footprints?for='+enc(state.symbol.lib_id));renderFpThumbs(results,from);};
$('searchFp').onclick=async()=>{const q=prompt('search footprints:');if(!q)return;const {results}=await jget('/api/footprints?q='+enc(q));renderFpThumbs(results,'search');};
function renderFpThumbs(results,from){
  if(!results.length){$('fpThumbs').innerHTML='<div class="muted x">none</div>';return;}
  $('fpThumbs').innerHTML=results.slice(0,40).map(f=>'<div class="thumb" data-fp="'+esc(f)+'" title="'+esc(f)+'"><img loading="lazy" src="/preview/fp.svg?fp_id='+enc(f)+'"><div class="tl">'+esc(f.split(':').pop())+'</div></div>').join('');
  $('fpThumbs').querySelectorAll('.thumb').forEach(t=>t.onclick=()=>chooseFp(t.dataset.fp));
}
async function chooseFp(fp){
  state.fp=fp;$('fpSlot').innerHTML='<b class="id" style="color:var(--accent)">'+esc(fp)+'</b>';
  const p=$('fpPrev');p.src='/preview/fp.svg?fp_id='+enc(fp);p.style.display='block';p.onclick=()=>lbImg(p.src);
  const copy=state.symbol&&state.symbol.lib_id.startsWith('House:');
  try{const res=await jpost('/api/footprint/attach',{fp_id:fp,symbol_lib_id:state.symbol?state.symbol.lib_id:'',copy:copy,pin_count:state.pinCount});
    state.fp=res.fp_id;$('fpSlot').innerHTML='<b class="id" style="color:var(--accent)">'+esc(res.fp_id)+'</b>';
    if(res.match===null)$('fpCheck').innerHTML='<div class="note warn">'+res.pad_count+' pads (no pin count to compare)</div>';
    else $('fpCheck').innerHTML='<div class="note '+(res.match?'ok':'bad')+'">'+res.pad_count+' pads vs '+res.pin_count+' pins — '+(res.match?'match ✓':'MISMATCH ✗')+'</div>';
  }catch(e){toast(e.message,'bad');}
}

// ── datasheet viewer ──
async function openDsViewer(file,host){
  host.innerHTML='<div class="muted x">loading…</div>';
  let meta;try{meta=await jget('/api/datasheet/meta?file='+enc(file));}catch(e){host.innerHTML='<div class="note bad">'+esc(e.message)+'</div>';return;}
  let pg=1;const total=meta.pages;
  function render(){
    const secs=Object.entries(meta.sections||{}).filter(([k,v])=>v&&v.length).map(([k,v])=>k+' p'+v[0]).join('  ');
    host.innerHTML='<div class="row"><button class="x" id="dsP">‹</button><span class="muted x">page '+pg+'/'+total+'</span><button class="x" id="dsN">›</button><span class="muted x" style="flex:1">'+esc(secs)+'</span></div><img class="dspage" src="/api/datasheet/png?file='+enc(file)+'&page='+pg+'">';
    host.querySelector('#dsP').onclick=()=>{if(pg>1){pg--;render();}};
    host.querySelector('#dsN').onclick=()=>{if(pg<total){pg++;render();}};
    host.querySelector('.dspage').onclick=()=>lbImg(host.querySelector('.dspage').src);
  }
  render();
}
function viewDatasheet(val,host){
  if(!val)return;
  if(/^https?:/i.test(val)){host.innerHTML='<a href="'+esc(val)+'" target="_blank" class="id">open '+esc(val)+' ↗</a>';return;}
  openDsViewer(val.split('/').pop(),host);
}
$('dsView').onclick=()=>{const v=$('m_datasheet').value.trim();if(!v)return toast('no datasheet','warn');viewDatasheet(v,$('dsBuildView'));};
$('dsUpload').onclick=()=>$('dsFile').click();
$('dsFile').onchange=async()=>{const f=$('dsFile').files[0];if(!f)return;
  const r=await fetch('/api/datasheet/upload?name='+enc(f.name),{method:'POST',body:f});const j=await r.json();
  if(!r.ok)return toast(j.error||'upload failed','bad');
  $('m_datasheet').value=j.name;toast('uploaded '+j.name,'ok');openDsViewer(j.name,$('dsBuildView'));};

// ── scaffold dialog ──
function pinRow(){const tb=$('pinTable').querySelector('tbody');const tr=document.createElement('tr');
  tr.innerHTML='<td><input class="pn" style="width:46px"></td><td><input class="pnm"></td><td><select class="pet">'+ETYPES.map(e=>'<option>'+e+'</option>').join('')+'</select></td><td><select class="psd"><option value="">auto</option><option>L</option><option>R</option><option>T</option><option>B</option></select></td><td><button type="button" class="x">✕</button></td>';
  tr.querySelector('button').onclick=()=>tr.remove();tb.appendChild(tr);}
$('addPin').onclick=pinRow;
$('scaffoldBtn').onclick=()=>{const tb=$('pinTable').querySelector('tbody');tb.innerHTML='';pinRow();pinRow();$('s_name').value='';$('scaffoldNote').innerHTML='';$('scaffoldDlg').showModal();};
$('cancelScaffold').onclick=()=>$('scaffoldDlg').close();
$('doScaffold').onclick=async()=>{
  const pins=[...$('pinTable').querySelectorAll('tbody tr')].map(tr=>({number:tr.querySelector('.pn').value.trim(),name:tr.querySelector('.pnm').value.trim(),etype:tr.querySelector('.pet').value,side:tr.querySelector('.psd').value})).filter(p=>p.number);
  const meta={name:$('s_name').value.trim(),ref_prefix:$('s_ref').value.trim()||'U',value:$('s_value').value.trim(),description:$('s_desc').value.trim(),fp_filters:$('s_fpf').value.trim()};
  if(!meta.name)return $('scaffoldNote').innerHTML='<div class="note bad">name required</div>';
  try{const r=await jpost('/api/scaffold',{meta,pins});
    state.symbol={lib_id:r.lib_id,fp_filters:meta.fp_filters};state.pinCount=r.pin_count;
    $('symSlot').innerHTML='<b class="id" style="color:var(--accent)">'+esc(r.lib_id)+'</b> <span class="tag house">House</span>';
    if(!$('m_value').value)$('m_value').value=meta.value;
    showSymPreview(r.lib_id);
    toast('scaffolded '+r.lib_id+(r.style_issues.length?' (style warnings)':''),r.style_issues.length?'warn':'ok');
    $('scaffoldDlg').close();
  }catch(e){$('scaffoldNote').innerHTML='<div class="note bad">'+esc(e.message)+'</div>';}
};

// ── save / build form ──
function buildRow(){
  const f={mpn:$('m_mpn').value.trim(),manufacturer:$('m_manufacturer').value.trim(),value:$('m_value').value.trim(),package:$('m_package').value.trim(),function:$('m_function').value.trim(),category:$('m_category').value.trim(),kp_keywords:$('m_keywords').value.trim(),notes:$('m_notes').value.trim(),datasheet:$('m_datasheet').value.trim(),datasheet_path:$('m_datasheet').value.trim(),lib_id:state.symbol?state.symbol.lib_id:'',fp_id:state.fp||''};
  const base=state.editRow?Object.assign({},state.editRow):{lifecycle_status:'active',preferred_distributor:'lcsc'};
  const row=Object.assign(base,f);
  if(state.editId)row.id=state.editId;
  return row;
}
$('saveBtn').onclick=async()=>{
  const row=buildRow();
  if(!row.lib_id&&!row.mpn&&!row.function)return toast('bind a symbol or add some detail first','bad');
  try{const r=await jpost('/api/catalog/save',{row});toast('saved '+r.id+' → '+r.stage,'ok');clearBuild();showTab('board');}
  catch(e){toast(e.message,'bad');}
};
$('clearBuild').onclick=()=>clearBuild();
function clearBuild(){
  state.editId=null;state.editRow=null;state.symbol=null;state.fp=null;state.pinCount=0;
  ['m_mpn','m_manufacturer','m_value','m_package','m_function','m_category','m_keywords','m_notes','m_datasheet'].forEach(i=>$(i).value='');
  $('symSlot').innerHTML='<span class="muted">— none —</span>';$('symPrev').style.display='none';$('pinList').innerHTML='';
  $('fpSlot').innerHTML='<span class="muted">— none —</span>';$('fpPrev').style.display='none';$('fpThumbs').innerHTML='';$('fpCheck').innerHTML='';
  $('dsBuildView').innerHTML='';$('editBanner').style.display='none';$('saveNote').innerHTML='';
}
function loadIntoBuild(r){
  state.editId=r.id;state.editRow=r;state.symbol=r.lib_id?{lib_id:r.lib_id,fp_filters:''}:null;state.fp=r.fp_id||null;state.pinCount=parseInt(r.pin_count||'0')||0;
  $('m_mpn').value=r.mpn||'';$('m_manufacturer').value=r.manufacturer||'';$('m_value').value=r.value||'';$('m_package').value=r.package||'';
  $('m_function').value=r.function||'';$('m_category').value=r.category||'';$('m_keywords').value=r.kp_keywords||'';$('m_notes').value=r.notes||'';
  $('m_datasheet').value=r.datasheet||r.datasheet_path||'';
  if(r.lib_id){$('symSlot').innerHTML='<b class="id" style="color:var(--accent)">'+esc(r.lib_id)+'</b>';showSymPreview(r.lib_id);}else{$('symSlot').innerHTML='<span class="muted">— none —</span>';$('symPrev').style.display='none';$('pinList').innerHTML='';}
  if(r.fp_id){$('fpSlot').innerHTML='<b class="id" style="color:var(--accent)">'+esc(r.fp_id)+'</b>';const p=$('fpPrev');p.src='/preview/fp.svg?fp_id='+enc(r.fp_id);p.style.display='block';p.onclick=()=>lbImg(p.src);}else{$('fpSlot').innerHTML='<span class="muted">— none —</span>';$('fpPrev').style.display='none';}
  $('fpThumbs').innerHTML='';$('fpCheck').innerHTML='';$('dsBuildView').innerHTML='';
  $('editBanner').style.display='block';$('editBanner').textContent='editing '+r.id+' ('+r.stage+') — Save updates this part';
}

// ── kanban board ──
async function loadProjects(){const {projects}=await jget('/api/projects');PROJECTS=projects;}
function projOptions(){return '<option value="">project…</option>'+PROJECTS.map(p=>'<option value="'+esc(p.path)+'">'+esc(p.name)+'</option>').join('');}
function lbl(r){return esc(r.mpn||r.lib_id||r.function||r.id);}
function miniChips(r){
  const prim=(r.no_mpn==='true'||r.no_mpn===true);
  const it=[['sym',!!r.lib_id]];if(!prim){it.push(['fp',!!r.fp_id]);it.push(['mpn',!!r.mpn]);}
  let html=it.map(x=>'<span class="chip '+(x[1]?'ok':'bad')+'">'+x[0]+' '+(x[1]?'✓':'✗')+'</span>').join('');
  const pc=r.pin_count,pad=r.pad_count;
  if(pc&&pad&&parseInt(pc)!==parseInt(pad))html+='<span class="chip" style="color:var(--warn);border-color:var(--warn)" title="pad/pin differ — review (advisory)">'+pad+'pad/'+pc+'pin</span>';
  return html;
}
function card(r){
  const ready=r.ready?'<span class="chip ok">ready</span>':'';
  const chips=r.stage==='wishlist'?'':miniChips(r);
  return '<div class="pcard" draggable="true" data-id="'+esc(r.id)+'">'+
    '<div class="row"><input type="checkbox" class="cb" data-id="'+esc(r.id)+'" style="width:auto"><div class="t" style="flex:1">'+lbl(r)+'</div>'+ready+'</div>'+
    '<div class="sub">'+esc(r.lib_id||'no symbol')+(r.fp_id?(' · '+esc(r.fp_id)):'')+'</div>'+
    (chips?'<div class="chips">'+chips+'</div>':'')+
    '<div class="acts"><button class="mv" data-id="'+esc(r.id)+'" data-dir="back"'+(r.stage==='wishlist'?' disabled':'')+'>←</button><button class="mv" data-id="'+esc(r.id)+'" data-dir="fwd"'+(r.stage==='library'?' disabled':'')+'>→</button></div></div>';
}
function visibleRows(){
  const q=$('boardFilter').value.trim().toLowerCase(),cat=$('catFilter').value;
  return Object.values(ROWS).filter(r=>{
    if(cat&&(r.category||'')!==cat)return false;
    if(q){const hay=((r.id||'')+' '+(r.mpn||'')+' '+(r.lib_id||'')+' '+(r.fp_id||'')+' '+(r.function||'')+' '+(r.category||'')).toLowerCase();if(hay.indexOf(q)<0)return false;}
    return true;
  });
}
function renderBoard(){
  const cols={wishlist:[],workbench:[],library:[]};
  visibleRows().forEach(r=>(cols[r.stage]||cols.wishlist).push(r));
  for(const st of ['wishlist','workbench','library']){
    $('col-'+st).innerHTML=cols[st].map(card).join('')||'<div class="muted x" style="padding:6px">—</div>';
    $('cnt-'+st).textContent=cols[st].length;
  }
  selected.forEach(id=>{const cb=document.querySelector('.cb[data-id="'+id.replace(/"/g,'\\"')+'"]');if(cb)cb.checked=true;});
  renderBulkbar();
}
async function loadBoard(){
  const {rows,mtime}=await jget('/api/catalog');lastCatMtime=mtime;
  ROWS={};const cats=new Set();
  rows.forEach(r=>{ROWS[r.id]=r;if(r.category)cats.add(r.category);});
  const cur=$('catFilter').value;
  $('catFilter').innerHTML='<option value="">all categories</option>'+[...cats].sort().map(c=>'<option'+(c===cur?' selected':'')+'>'+esc(c)+'</option>').join('');
  renderBoard();
}
$('boardFilter').oninput=renderBoard;$('catFilter').onchange=renderBoard;
async function moveTo(id,stage){
  if(!stage||!ROWS[id]||ROWS[id].stage===stage)return;
  if(stage==='library'){const r=await jpost('/api/catalog/promote',{id});if(!r.ok){toast('Cannot promote '+id+' — missing: '+r.missing.join(', '),'bad');return;}toast(id+' → Library','ok');}
  else{await jpost('/api/catalog/stage',{id,stage});}
  await loadBoard();loadStandardIfOpen();
}
$('addIdea').onclick=async()=>{const d=$('ideaDesc').value.trim();if(!d)return;await jpost('/api/wishlist/add',{description:d});$('ideaDesc').value='';loadBoard();};

// board events (delegated; columns/board are static)
(function wireBoard(){
  const board=$('view-board');
  board.addEventListener('dragstart',e=>{const c=e.target.closest('.pcard');if(c){dragging=true;e.dataTransfer.setData('text/plain',c.dataset.id);e.dataTransfer.effectAllowed='move';}});
  board.addEventListener('dragend',()=>{dragging=false;document.querySelectorAll('.col').forEach(c=>c.classList.remove('drop'));});
  document.querySelectorAll('.col').forEach(col=>{
    col.addEventListener('dragover',e=>{e.preventDefault();col.classList.add('drop');});
    col.addEventListener('dragleave',()=>col.classList.remove('drop'));
    col.addEventListener('drop',e=>{e.preventDefault();col.classList.remove('drop');const id=e.dataTransfer.getData('text/plain');if(id)moveTo(id,col.dataset.stage);});
  });
  board.addEventListener('click',e=>{
    const mv=e.target.closest('.mv');if(mv){const id=mv.dataset.id;moveTo(id,mv.dataset.dir==='fwd'?NEXT[ROWS[id].stage]:PREV[ROWS[id].stage]);return;}
    const cb=e.target.closest('.cb');if(cb){if(cb.checked)selected.add(cb.dataset.id);else selected.delete(cb.dataset.id);renderBulkbar();return;}
    const c=e.target.closest('.pcard');if(c)openDrawer(c.dataset.id);
  });
})();

// ── bulk ──
function renderBulkbar(){
  const n=selected.size,bb=$('bulkbar');
  if(!n){bb.style.display='none';bb.innerHTML='';return;}
  bb.style.display='flex';
  bb.innerHTML='<span class="x">'+n+' selected</span><button class="x" data-bulk="workbench">→ Workbench</button><button class="x" data-bulk="library">→ Library (promote)</button><button class="x" data-bulk="delete">Delete</button><button class="x ghost" data-bulk="clear">clear</button>';
  bb.querySelectorAll('[data-bulk]').forEach(b=>b.onclick=()=>bulk(b.dataset.bulk));
}
async function bulk(act){
  if(act==='clear'){selected.clear();renderBoard();return;}
  const ids=[...selected];let ok=0,fail=0;
  for(const id of ids){try{
    if(act==='delete')await jpost('/api/catalog/delete',{id}),ok++;
    else if(act==='library'){const r=await jpost('/api/catalog/promote',{id});r.ok?ok++:fail++;}
    else{await jpost('/api/catalog/stage',{id,stage:act});ok++;}
  }catch(e){fail++;}}
  selected.clear();toast(act+': '+ok+' ok'+(fail?', '+fail+' failed':''),fail?'warn':'ok');
  await loadBoard();loadStandardIfOpen();
}

// ── drawer ──
function closeDrawer(){$('drawer').classList.remove('open');$('scrim').style.display='none';}
$('scrim').onclick=closeDrawer;
function fieldRows(r){
  const ks=[['mpn','MPN'],['manufacturer','Mfr'],['value','Value'],['package','Package'],['function','Function'],['category','Category'],['symbol_source','Source'],['pin_count','Pins'],['pad_count','Pads'],['notes','Notes']];
  return ks.filter(k=>r[k[0]]).map(k=>'<div class="f"><span class="k">'+k[1]+'</span><span>'+esc(r[k[0]])+'</span></div>').join('');
}
function openDrawer(id){
  const r=ROWS[id];if(!r)return;
  const ds=r.datasheet||r.datasheet_path||'';
  let h='<div class="row"><h2 style="flex:1;margin:0">'+lbl(r)+'</h2><button class="x" id="dwClose">✕</button></div>';
  h+='<div class="muted x">'+esc(r.id)+' · stage '+esc(r.stage)+' '+(r.ready?'<span class="chip ok">ready</span>':'<span class="chip bad">blocked</span>')+'</div>';
  if(r.missing&&r.missing.length)h+='<div class="note bad" style="margin-top:6px">missing: '+r.missing.map(esc).join(', ')+'</div>';
  if(r.lib_id)h+='<div class="lab2">Symbol · '+esc(r.lib_id)+'</div><img class="previmg" id="dwSym" src="/preview/sym.svg?lib_id='+enc(r.lib_id)+'"><div id="dwPins"></div>';
  if(r.fp_id)h+='<div class="lab2">Footprint · '+esc(r.fp_id)+'</div><img class="previmg" id="dwFp" src="/preview/fp.svg?fp_id='+enc(r.fp_id)+'">';
  h+='<div class="dwfields">'+fieldRows(r)+'</div>';
  if(ds)h+='<div class="lab2">Datasheet</div><div id="dwDs"></div>';
  h+='<div class="foot"><button class="primary" id="dwEdit">Edit</button>'+(r.stage!=='library'?'<button id="dwPromote">Promote ▸ Library</button>':'')+'<button class="ghost" id="dwDelete">Delete</button></div>';
  if(r.stage==='library')h+='<div class="row" style="margin-top:6px"><select id="dwProj">'+projOptions()+'</select><button id="dwSync">Sync</button></div>';
  h+='<div class="row" style="margin-top:6px"><span class="muted x">move</span><button class="x" id="dwBack"'+(r.stage==='wishlist'?' disabled':'')+'>←</button><button class="x" id="dwFwd"'+(r.stage==='library'?' disabled':'')+'>→</button></div><div id="dwNote"></div>';
  $('drawerBody').innerHTML=h;$('drawer').classList.add('open');$('scrim').style.display='block';
  $('dwClose').onclick=closeDrawer;
  if(r.lib_id){$('dwSym').onclick=()=>lbImg($('dwSym').src);loadPins(r.lib_id,$('dwPins'));}
  if(r.fp_id)$('dwFp').onclick=()=>lbImg($('dwFp').src);
  if(ds)viewDatasheet(ds,$('dwDs'));
  $('dwEdit').onclick=()=>{loadIntoBuild(r);closeDrawer();showTab('build');};
  $('dwDelete').onclick=async()=>{if(!confirm('Delete '+r.id+'?'))return;await jpost('/api/catalog/delete',{id:r.id});toast('deleted '+r.id,'ok');closeDrawer();loadBoard();loadStandardIfOpen();};
  if($('dwPromote'))$('dwPromote').onclick=async()=>{const x=await jpost('/api/catalog/promote',{id:r.id});if(x.ok){toast(r.id+' → Library','ok');closeDrawer();loadBoard();loadStandardIfOpen();}else $('dwNote').innerHTML='<div class="note bad">missing: '+x.missing.map(esc).join(', ')+'</div>';};
  if($('dwSync'))$('dwSync').onclick=async()=>{const p=$('dwProj').value;if(!p)return toast('pick a project','warn');const x=await jpost('/api/sync',{id:r.id,project:p});$('dwNote').innerHTML='<div class="note '+(x.ok?'ok':'bad')+'">'+esc(x.message)+'</div>';if(x.ok)toast('synced','ok');};
  $('dwBack').onclick=()=>{const s=PREV[r.stage];closeDrawer();moveTo(r.id,s);};
  $('dwFwd').onclick=()=>{const s=NEXT[r.stage];closeDrawer();moveTo(r.id,s);};
}

// ── standard ──
async function loadStandard(){
  const {items}=await jget('/api/standard');
  $('stdPanel').innerHTML=items.map(e=>{
    let cov,cls;if(e.stage==='library'){cov='✓ in Library';cls='lib';}else if(e.stage){cov='◐ '+e.stage;cls='pipe';}else{cov='○ not added';cls='none';}
    return '<div class="stdrow"><span class="cov '+cls+'">'+cov+'</span><b>'+esc(e.name)+'</b> <span class="muted">'+esc(e.lib_id)+'</span><span style="flex:1"></span>'+(e.in_catalog?'':'<button class="x" data-std="'+esc(e.id)+'">→ Wishlist</button>')+'</div>';
  }).join('');
  $('stdPanel').querySelectorAll('[data-std]').forEach(b=>b.onclick=async()=>{await jpost('/api/standard/add',{id:b.dataset.std});toast('added '+b.dataset.std+' → Wishlist','ok');loadStandard();});
}
function loadStandardIfOpen(){if($('view-standard').classList.contains('active'))loadStandard();}
$('seedAll').onclick=async()=>{const {items}=await jget('/api/standard');const todo=items.filter(e=>!e.in_catalog);for(const e of todo){try{await jpost('/api/standard/add',{id:e.id});}catch(_){}}toast('seeded '+todo.length+' part(s)','ok');loadStandard();};

// ── misc ──
$('reglibs').onclick=async()=>{setStatus('registering libs…');await jpost('/api/libtable/register',{stock:true});setStatus('libs registered');toast('stock + House libraries registered','ok');};

document.addEventListener('keydown',e=>{
  if(e.key==='Escape'){if($('lightbox').open)$('lightbox').close();else if(drawerOpen())closeDrawer();return;}
  const tag=(e.target.tagName||'').toLowerCase();if(tag==='input'||tag==='textarea'||tag==='select')return;
  if(e.key==='1')showTab('board');else if(e.key==='2')showTab('build');else if(e.key==='3')showTab('standard');
  else if(e.key==='/'){showTab('build');setTimeout(()=>$('q').focus(),0);e.preventDefault();}
});

async function pollBoard(){
  if(document.hidden||polling||uiBusy()||!$('view-board').classList.contains('active'))return;
  polling=true;
  try{const {mtime}=await jget('/api/catalog/mtime');if(lastCatMtime!==null&&mtime!==lastCatMtime)await loadBoard();}catch(e){}finally{polling=false;}
}
setInterval(pollBoard,3000);

$('libchip').textContent='libraries: ready';
loadProjects().then(loadBoard);
</script>
</body></html>
"""
