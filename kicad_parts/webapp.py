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

from . import index, catalog, scaffold, preview, houselib, libtable, standard, symmodel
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
                if path == "/api/symbol/model":
                    try:
                        return self._send(200, symmodel.load_model(q.get("lib_id", "")))
                    except ValueError as e:
                        return self._err(400, str(e))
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
                if path == "/api/datasheet/pins":
                    return self._ds_pins(q)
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
                    if path == "/api/symbol/save":
                        return self._post_symbol_save(body)
                    if path == "/api/symbol/clone":
                        return self._post_symbol_clone(body)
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

        def _post_symbol_save(self, body):
            res = symmodel.save_model(body)
            state.invalidate()
            return self._send(200, res)

        def _post_symbol_clone(self, body):
            new_lib = symmodel.clone_to_house(body.get("lib_id", ""), body.get("name"))
            state.invalidate()
            return self._send(200, {"lib_id": new_lib})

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

        def _ds_pins(self, q):
            """DRAFT pin table extracted from a local datasheet, to seed the scaffold dialog.
            Best-effort — the user verifies against the rendered pinout figure."""
            if not shutil.which("pdftotext"):
                return self._err(400, "poppler not installed (pdftotext) — extraction unavailable")
            p = self._ds_resolve(q.get("file", ""))
            if not p:
                return self._err(404, "datasheet not found")
            from kicad_bench import datasheet as dsmod
            root = paths.parts_root()
            pages = dsmod._cached_or_live_pages(root, p)
            loc = dsmod._locate_pages(pages)
            _toc = dsmod._toc_pages(loc) | dsmod._leader_toc_pages(pages)
            pinout = [pg for pg in loc.get("pinout", []) if pg not in _toc]
            r = dsmod.extract_pin_table(pages, pinout, q.get("package") or None)
            return self._send(200, r)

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
/* ── editor ── */
.ed-bar{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:8px}
.ed-tools{display:flex;gap:4px;align-items:center;flex-wrap:wrap;margin-bottom:8px}
.ed-tools button{padding:6px 10px}
.ed-tools button.on{background:var(--accent);color:#08203a;border-color:var(--accent);font-weight:600}
.ed-main{display:grid;grid-template-columns:1fr 320px;gap:10px;align-items:start}
@media(max-width:820px){.ed-main{grid-template-columns:1fr}}
#ecanvasWrap{position:relative;background:#0e0f12;border:1px solid var(--line);border-radius:8px;height:62vh;overflow:hidden;touch-action:none;user-select:none}
#ecanvas{width:100%;height:100%;display:block}
#edHint{position:absolute;left:8px;bottom:6px;right:8px;color:#9aa3ad;pointer-events:none;background:#0e0f12d0;border-radius:5px;padding:2px 5px}
#einspect{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:10px;max-height:62vh;overflow:auto}
.ed-f{margin:5px 0} .ed-f>label{font-size:11px;color:var(--dim);display:block;margin:0 0 2px}
.ed-g2{display:grid;grid-template-columns:1fr 1fr;gap:6px} .ed-g3{display:grid;grid-template-columns:1fr 1fr 1fr;gap:6px}
.ed-h{font-size:12px;text-transform:uppercase;letter-spacing:.05em;color:var(--dim);margin:10px 0 4px;display:flex;align-items:center;gap:6px}
.ed-chk{display:flex;align-items:center;gap:6px;font-size:12px} .ed-chk input{width:auto}
#edSymPanel .prow{display:flex;gap:6px;align-items:center;border-bottom:1px solid var(--line);padding:4px 0;font-size:12px}
#edSymPanel .prow .pk{width:84px;flex:none;color:var(--dim);overflow:hidden;text-overflow:ellipsis}
#eground svg,#eground img{display:block;max-width:100%;background:#fff;border:1px solid var(--line);border-radius:8px;padding:6px;margin-top:6px}
/* canvas element colours are inlined per element in edRenderCanvas (EC palette) so they
   render regardless of CSS quirks (an SVG <line> with no stroke is invisible) */
</style></head>
<body>
<header>
  <h1>kicad-parts</h1>
  <nav class="tabs">
    <button class="tab active" data-tab="board">Board</button>
    <button class="tab" data-tab="build">Build</button>
    <button class="tab" data-tab="editor">Editor</button>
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
        <img id="symPrev" class="previmg" style="display:none" alt=""><div id="pinList"></div>
        <button class="x" id="editSymBtn" style="display:none;margin-top:6px">✎ Edit graphically</button></div>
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

<!-- ── EDITOR ── -->
<section class="view" id="view-editor">
  <div id="edPick">
    <div class="card">
      <h2>Graphical symbol editor <span class="muted x" style="font-weight:400">— pick a House symbol to edit, or a stock symbol to clone &amp; edit</span></h2>
      <div class="row"><input id="edQ" placeholder="search symbols to edit — House (editable) or stock (clone)"><button id="edNew" class="primary">＋ New blank</button></div>
      <div class="res" id="edResults"><div class="muted" style="padding:8px">Type to search. House symbols open directly; stock symbols are cloned into House first.</div></div>
    </div>
  </div>
  <div id="edWorkspace" style="display:none">
    <div class="ed-bar">
      <button class="ghost x" id="edBack">‹ pick</button>
      <b id="edName" class="id" style="color:var(--accent)">—</b>
      <span class="muted x">unit</span><select id="edUnit" style="width:auto"></select>
      <span class="sp"></span>
      <button class="x" id="edUndo" title="undo" disabled>↶</button>
      <button class="x" id="edRedo" title="redo" disabled>↷</button>
      <button class="x" id="edZoomOut">－</button><button class="x" id="edFit">fit</button><button class="x" id="edZoomIn">＋</button>
      <button class="primary" id="edSave">Save</button>
    </div>
    <div class="ed-tools" id="edTools">
      <button data-tool="select" class="on" title="select / move">▭ select</button>
      <button data-tool="pin" title="add pin">⊣ pin</button>
      <button data-tool="rectangle" title="add rectangle">▢ rect</button>
      <button data-tool="polyline" title="add polyline">∠ line</button>
      <button data-tool="arc" title="add arc">⌒ arc</button>
      <button data-tool="circle" title="add circle">◯ circ</button>
      <button data-tool="text" title="add text">T text</button>
      <span class="sp"></span>
      <button class="x" id="edDup" title="duplicate" disabled>⧉ dup</button>
      <button class="x" id="edDel" title="delete" disabled>🗑 del</button>
    </div>
    <div class="ed-main">
      <div>
        <div id="ecanvasWrap"><svg id="ecanvas" xmlns="http://www.w3.org/2000/svg"></svg>
          <div id="edHint" class="muted x">select a tool, then tap the canvas to add · tap an element to edit · drag to move · two-finger pinch to zoom</div></div>
        <div id="eground"></div>
      </div>
      <div id="einspect"><div class="muted x">Nothing selected. Tap an element, or use the Symbol panel below.</div>
        <div id="edSymPanel"></div></div>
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
    <div class="row" style="margin-top:8px;display:flex;gap:6px;align-items:center">
      <input id="s_dsfile" placeholder="seed pins from datasheet in Datasheets/ (e.g. ap2112k-3.3.pdf)" style="flex:1">
      <input id="s_dspkg" placeholder="package (opt)" style="width:120px">
      <button type="button" class="x" id="seedPins">Seed pins ⤓</button>
    </div>
    <div id="seedNote" style="font-size:12px;color:var(--muted);margin:3px 0"></div>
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
  if(name==='editor'){if($('edWorkspace').style.display==='none')setTimeout(()=>$('edQ').focus(),0);}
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
function showSymPreview(id){const p=$('symPrev');p.src='/preview/sym.svg?lib_id='+enc(id);p.style.display='block';p.onclick=()=>lbImg(p.src);loadPins(id,$('pinList'));
  const b=$('editSymBtn');b.style.display='block';b.textContent=id.startsWith('House:')?'✎ Edit graphically':'✎ Clone to House & edit';b.onclick=()=>{showTab('editor');openEditor(id);};}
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
// Seed the pin table from a local datasheet (DRAFT — kicad-bench extractor; verify vs figure).
$('seedPins').onclick=async()=>{
  const f=$('s_dsfile').value.trim(); if(!f)return toast('enter a datasheet filename','warn');
  const pkg=$('s_dspkg').value.trim();
  $('seedNote').textContent='extracting…';
  let r; try{r=await jget('/api/datasheet/pins?file='+enc(f)+(pkg?'&package='+enc(pkg):''));}
  catch(e){$('seedNote').textContent='';return toast(e.message,'warn');}
  const tb=$('pinTable').querySelector('tbody');
  if(r.pins&&r.pins.length){tb.innerHTML='';
    r.pins.forEach(p=>{pinRow();const tr=tb.lastChild;
      tr.querySelector('.pn').value=p.number;tr.querySelector('.pnm').value=p.name;
      tr.querySelector('.pet').value=p.etype;});
    if(!$('s_name').value)$('s_name').value=f.replace(/\\.pdf$/i,'');
  }
  const av=r.packages_available||[],warn=(r.warnings||[]).join(' ');
  $('seedNote').innerHTML='<b>'+esc(r.confidence)+'</b> draft · '+(r.pins?r.pins.length:0)+' pins'
    +(av.length>1?' · packages: '+esc(av.join(', ')):'')+(warn?' — '+esc(warn):'');
  if(av.length>1&&!pkg)toast('multi-package table — set a package and re-seed','warn');
};
$('scaffoldBtn').onclick=()=>{const tb=$('pinTable').querySelector('tbody');tb.innerHTML='';pinRow();pinRow();$('s_name').value='';$('s_dsfile').value='';$('s_dspkg').value='';$('seedNote').textContent='';$('scaffoldNote').innerHTML='';$('scaffoldDlg').showModal();};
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
  $('symSlot').innerHTML='<span class="muted">— none —</span>';$('symPrev').style.display='none';$('pinList').innerHTML='';$('editSymBtn').style.display='none';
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
  h+='<div class="foot"><button class="primary" id="dwEdit">Edit</button>'+(r.lib_id?'<button id="dwEditSym">✎ Symbol</button>':'')+(r.stage!=='library'?'<button id="dwPromote">Promote ▸ Library</button>':'')+'<button class="ghost" id="dwDelete">Delete</button></div>';
  if(r.stage==='library')h+='<div class="row" style="margin-top:6px"><select id="dwProj">'+projOptions()+'</select><button id="dwSync">Sync</button></div>';
  h+='<div class="row" style="margin-top:6px"><span class="muted x">move</span><button class="x" id="dwBack"'+(r.stage==='wishlist'?' disabled':'')+'>←</button><button class="x" id="dwFwd"'+(r.stage==='library'?' disabled':'')+'>→</button></div><div id="dwNote"></div>';
  $('drawerBody').innerHTML=h;$('drawer').classList.add('open');$('scrim').style.display='block';
  $('dwClose').onclick=closeDrawer;
  if(r.lib_id){$('dwSym').onclick=()=>lbImg($('dwSym').src);loadPins(r.lib_id,$('dwPins'));}
  if(r.fp_id)$('dwFp').onclick=()=>lbImg($('dwFp').src);
  if(ds)viewDatasheet(ds,$('dwDs'));
  $('dwEdit').onclick=()=>{loadIntoBuild(r);closeDrawer();showTab('build');};
  if($('dwEditSym'))$('dwEditSym').onclick=()=>{closeDrawer();showTab('editor');openEditor(r.lib_id);};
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

// ══ graphical symbol editor ══════════════════════════════════════════════════════
const GRIDMM=1.27, PINSTYLES=["line","inverted","clock","inverted_clock","input_low","clock_low","output_low","edge_clock_high","non_logic"], FILLS=["none","outline","background"];
let ED={model:null,libId:null,unit:0,sel:null,tool:'select',view:{s:8,ox:0,oy:0},hist:[],hpos:-1,dirty:false};
// dark-mode canvas palette (inlined onto every element so it never depends on CSS)
const EC={grid:'#23262c',axis:'#3a414e',pin:'#ff7a6b',gfx:'#62b6ff',gfxbg:'#62b6ff26',gfxout:'#62b6ff55',ptext:'#5fd38a',gtext:'#62b6ff',lbl:'#dfe4ea',num:'#ffb454',sel:'#ffd23f',handle:'#ffd23f'};
const snap=v=>Math.round(v/GRIDMM)*GRIDMM;
const r4=v=>Math.round(v*1e4)/1e4;
const toPx=(x,y)=>[ED.view.ox+x*ED.view.s, ED.view.oy-y*ED.view.s];
const toMM=(px,py)=>[(px-ED.view.ox)/ED.view.s,(ED.view.oy-py)/ED.view.s];
const HTmm=()=>10/ED.view.s;
function selEl(){if(!ED.sel||!ED.model)return null;const u=ED.model.units[ED.unit];
  if(ED.sel.type==='pin')return u&&u.pins[ED.sel.idx];
  if(ED.sel.type==='gfx')return u&&u.graphics[ED.sel.idx];
  if(ED.sel.type==='prop')return ED.model.properties[ED.sel.idx];}

// ── open / pick ──
let edTimer;
$('edQ').addEventListener('input',()=>{clearTimeout(edTimer);edTimer=setTimeout(edSearch,200);});
async function edSearch(){const q=$('edQ').value.trim();
  if(!q){$('edResults').innerHTML='<div class="muted" style="padding:8px">Type to search.</div>';return;}
  const {results}=await jget('/api/search?q='+enc(q));
  $('edResults').innerHTML=results.map(r=>{const t=r.source==='house'?'<span class="tag house">House</span>':'<span class="tag">stock→clone</span>';
    return '<div class="hit" data-id="'+esc(r.lib_id)+'"><span class="id">'+esc(r.lib_id)+'</span>'+t+'<span class="d">'+esc(r.description)+'</span></div>';}).join('')||'<div class="muted" style="padding:8px">no matches</div>';
  $('edResults').querySelectorAll('.hit').forEach(el=>el.onclick=()=>openEditor(el.dataset.id));}
$('edNew').onclick=()=>{const nm=(prompt('New symbol name (House:):')||'').trim();if(!nm)return;
  ED.model={lib_id:'House:'+nm,name:nm,editable:true,base_mtime:null,properties:[
    {key:'Reference',value:'U',x:0,y:5.08,rot:0,size:1.27,italic:false,hide:false},
    {key:'Value',value:nm,x:0,y:-5.08,rot:0,size:1.016,italic:true,hide:false},
    {key:'Footprint',value:'',x:0,y:0,rot:0,size:1.27,italic:false,hide:true},
    {key:'Datasheet',value:'',x:0,y:0,rot:0,size:1.27,italic:false,hide:true}],
    units:[{id:'unit/0',name:nm+'_1_1',graphics:[],pins:[]}]};
  ED.libId='House:'+nm;ED.unit=0;ED.sel=null;ED.hist=[];ED.hpos=-1;ED.dirty=true;pushHistory();
  $('edPick').style.display='none';$('edWorkspace').style.display='block';edFit();edRender();};
$('edBack').onclick=()=>{if(ED.dirty&&!confirm('Discard unsaved edits?'))return;
  $('edWorkspace').style.display='none';$('edPick').style.display='block';ED.model=null;ED.dirty=false;};
async function openEditor(libId,keep){
  let m;try{m=await jget('/api/symbol/model?lib_id='+enc(libId));}catch(e){return toast(e.message,'bad');}
  if(!m.editable){
    if(libId.startsWith('House:'))return toast(m.note||'read-only symbol','warn');
    const nm=(prompt('Clone '+libId+' into House as:',libId.split(':').pop())||'').trim();if(!nm)return;
    let r;try{r=await jpost('/api/symbol/clone',{lib_id:libId,name:nm});}catch(e){return toast(e.message,'bad');}
    toast('cloned → '+r.lib_id,'ok');return openEditor(r.lib_id);}
  ED.model=m;ED.libId=m.lib_id;ED.unit=0;ED.sel=null;ED.hist=[];ED.hpos=-1;ED.dirty=false;pushHistory();
  $('edPick').style.display='none';$('edWorkspace').style.display='block';
  if(!keep)edFit();edRender();}

// ── history ──
function snapshot(){return JSON.stringify({name:ED.model.name,properties:ED.model.properties,units:ED.model.units});}
function pushHistory(){ED.hist=ED.hist.slice(0,ED.hpos+1);ED.hist.push(snapshot());if(ED.hist.length>80)ED.hist.shift();ED.hpos=ED.hist.length-1;}
function restore(s){const o=JSON.parse(s);ED.model.name=o.name;ED.model.properties=o.properties;ED.model.units=o.units;
  if(ED.unit>=ED.model.units.length)ED.unit=0;ED.sel=null;}
$('edUndo').onclick=()=>{if(ED.hpos>0){ED.hpos--;restore(ED.hist[ED.hpos]);ED.dirty=true;edRender();}};
$('edRedo').onclick=()=>{if(ED.hpos<ED.hist.length-1){ED.hpos++;restore(ED.hist[ED.hpos]);ED.dirty=true;edRender();}};
function act(fn){pushHistory();fn();ED.dirty=true;edRender();}

// ── geometry helpers ──
function pinSeg(p){const r=p.rot*Math.PI/180;return [[p.x,p.y],[p.x+p.length*Math.cos(r),p.y+p.length*Math.sin(r)]];}
function d2(a,b){return Math.hypot(a[0]-b[0],a[1]-b[1]);}
function distSeg(p,a,b){const vx=b[0]-a[0],vy=b[1]-a[1];const L=vx*vx+vy*vy;if(L<1e-9)return d2(p,a);
  let t=((p[0]-a[0])*vx+(p[1]-a[1])*vy)/L;t=Math.max(0,Math.min(1,t));return d2(p,[a[0]+t*vx,a[1]+t*vy]);}
function circ3(a,b,c){const d=2*(a[0]*(b[1]-c[1])+b[0]*(c[1]-a[1])+c[0]*(a[1]-b[1]));if(Math.abs(d)<1e-9)return null;
  const a2=a[0]*a[0]+a[1]*a[1],b2=b[0]*b[0]+b[1]*b[1],c2=c[0]*c[0]+c[1]*c[1];
  const ux=(a2*(b[1]-c[1])+b2*(c[1]-a[1])+c2*(a[1]-b[1]))/d, uy=(a2*(c[0]-b[0])+b2*(a[0]-c[0])+c2*(b[0]-a[0]))/d;
  return {c:[ux,uy],r:Math.hypot(a[0]-ux,a[1]-uy)};}
function arcPts(s,m,e){const o=circ3(s,m,e);if(!o)return [s,m,e];const a0=Math.atan2(s[1]-o.c[1],s[0]-o.c[0]);
  let a1=Math.atan2(e[1]-o.c[1],e[0]-o.c[0]),am=Math.atan2(m[1]-o.c[1],m[0]-o.c[0]);const TAU=2*Math.PI;
  const nm=a=>{while(a<a0)a+=TAU;while(a>=a0+TAU)a-=TAU;return a;};let amn=nm(am),a1n=nm(a1);
  const end=amn<=a1n?a1n:a1n-TAU,out=[];for(let i=0;i<=24;i++){const a=a0+(end-a0)*i/24;out.push([o.c[0]+o.r*Math.cos(a),o.c[1]+o.r*Math.sin(a)]);}return out;}
function gfxBounds(g){const pts=[];if(g.kind==='rectangle'){pts.push(g.start,g.end);}
  else if(g.kind==='circle'){pts.push([g.center[0]-g.radius,g.center[1]-g.radius],[g.center[0]+g.radius,g.center[1]+g.radius]);}
  else if(g.kind==='polyline'){g.pts.forEach(p=>pts.push(p));}
  else if(g.kind==='arc'){arcPts(g.start,g.mid,g.end).forEach(p=>pts.push(p));}
  else if(g.kind==='text'){pts.push([g.x,g.y]);}return pts;}
function hitGfx(g,mm){const HT=HTmm();
  if(g.kind==='rectangle'){const x1=Math.min(g.start[0],g.end[0]),x2=Math.max(g.start[0],g.end[0]),y1=Math.min(g.start[1],g.end[1]),y2=Math.max(g.start[1],g.end[1]);
    if(mm[0]>=x1-HT&&mm[0]<=x2+HT&&mm[1]>=y1-HT&&mm[1]<=y2+HT)return Math.abs(mm[0]-x1)<HT||Math.abs(mm[0]-x2)<HT||Math.abs(mm[1]-y1)<HT||Math.abs(mm[1]-y2)<HT||(g.fill&&g.fill!=='none');}
  else if(g.kind==='circle'){const d=d2(mm,g.center);return Math.abs(d-g.radius)<HT||(g.fill&&g.fill!=='none'&&d<g.radius);}
  else if(g.kind==='polyline'){for(let i=0;i+1<g.pts.length;i++)if(distSeg(mm,g.pts[i],g.pts[i+1])<HT)return true;}
  else if(g.kind==='arc'){const a=arcPts(g.start,g.mid,g.end);for(let i=0;i+1<a.length;i++)if(distSeg(mm,a[i],a[i+1])<HT)return true;}
  else if(g.kind==='text'){return d2(mm,[g.x,g.y])<HT*1.6;}return false;}

// ── view fit / zoom ──
function allPts(){const out=[];if(!ED.model)return out;const u=ED.model.units[ED.unit];
  if(u){u.pins.forEach(p=>{const[a,b]=pinSeg(p);out.push(a,b);});u.graphics.forEach(g=>gfxBounds(g).forEach(p=>out.push(p)));}
  ED.model.properties.forEach(p=>{if(!p.hide)out.push([p.x,p.y]);});return out;}
function edFit(){const w=$('ecanvasWrap');const W=w.clientWidth||600,H=w.clientHeight||400;const pts=allPts();
  let x1=-6.35,y1=-6.35,x2=6.35,y2=6.35;if(pts.length){x1=Math.min(...pts.map(p=>p[0]));x2=Math.max(...pts.map(p=>p[0]));y1=Math.min(...pts.map(p=>p[1]));y2=Math.max(...pts.map(p=>p[1]));}
  const sx=(x2-x1)||10,sy=(y2-y1)||10;ED.view.s=Math.max(2,Math.min(W/sx,H/sy)*0.82);
  const cx=(x1+x2)/2,cy=(y1+y2)/2;ED.view.ox=W/2-cx*ED.view.s;ED.view.oy=H/2+cy*ED.view.s;}
$('edZoomIn').onclick=()=>{ED.view.s*=1.25;edRenderCanvas();};
$('edZoomOut').onclick=()=>{ED.view.s/=1.25;edRenderCanvas();};
$('edFit').onclick=()=>{edFit();edRenderCanvas();};

// ── render ──
function edRender(){if(!ED.model)return;
  $('edName').textContent=ED.model.name+(ED.dirty?' •':'');
  const us=ED.model.units;$('edUnit').innerHTML=us.map((u,i)=>'<option value="'+i+'"'+(i===ED.unit?' selected':'')+'>'+esc(u.name)+' ('+u.pins.length+'p/'+u.graphics.length+'g)</option>').join('');
  $('edUndo').disabled=ED.hpos<=0;$('edRedo').disabled=ED.hpos>=ED.hist.length-1;
  $('edDel').disabled=$('edDup').disabled=!ED.sel;
  edRenderCanvas();edInspect();edSymPanel();}
function svgEl(tag,a){let s='<'+tag;for(const k in a)s+=' '+k+'="'+a[k]+'"';return s+'/>';}
function edRenderCanvas(){const wrap=$('ecanvasWrap'),svg=$('ecanvas');const W=wrap.clientWidth||600,H=wrap.clientHeight||400;
  svg.setAttribute('viewBox','0 0 '+W+' '+H);svg.setAttribute('width',W);svg.setAttribute('height',H);
  let out='';
  // grid + axis
  const px=GRIDMM*ED.view.s;if(px>=7){const[mnx,mxy]=toMM(0,0),[mxx,mny]=toMM(W,H);let n=0;
    for(let gx=Math.floor(mnx/GRIDMM)*GRIDMM;gx<=mxx&&n<500;gx+=GRIDMM,n++){const[sx]=toPx(gx,0);out+='<line x1="'+sx+'" y1="0" x2="'+sx+'" y2="'+H+'" stroke="'+EC.grid+'" stroke-width="1"/>';}
    for(let gy=Math.floor(mny/GRIDMM)*GRIDMM;gy<=mxy&&n<1000;gy+=GRIDMM,n++){const[,sy]=toPx(0,gy);out+='<line x1="0" y1="'+sy+'" x2="'+W+'" y2="'+sy+'" stroke="'+EC.grid+'" stroke-width="1"/>';}}
  const[ax,ay]=toPx(0,0);out+='<line x1="'+ax+'" y1="0" x2="'+ax+'" y2="'+H+'" stroke="'+EC.axis+'" stroke-width="1.5"/><line x1="0" y1="'+ay+'" x2="'+W+'" y2="'+ay+'" stroke="'+EC.axis+'" stroke-width="1.5"/>';
  const u=ED.model.units[ED.unit];
  // properties (symbol-level, visible)
  ED.model.properties.forEach((p,i)=>{if(p.hide)return;const[x,y]=toPx(p.x,p.y);const sel=ED.sel&&ED.sel.type==='prop'&&ED.sel.idx===i;
    out+='<text x="'+x+'" y="'+y+'" fill="'+(sel?EC.sel:EC.ptext)+'" font-size="'+Math.max(9,p.size*ED.view.s)+'" text-anchor="middle" dominant-baseline="middle">'+esc((p.key==='Reference'||p.key==='Value')?p.value:p.key)+'</text>';});
  // graphics
  if(u)u.graphics.forEach((g,i)=>{const sel=ED.sel&&ED.sel.type==='gfx'&&ED.sel.idx===i;const sc=sel?EC.sel:EC.gfx,sw=sel?8:6;
    const fc=g.fill==='background'?EC.gfxbg:(g.fill==='outline'?EC.gfxout:'none');
    if(g.kind==='rectangle'){const[x1,y1]=toPx(g.start[0],g.start[1]),[x2,y2]=toPx(g.end[0],g.end[1]);out+='<rect x="'+Math.min(x1,x2)+'" y="'+Math.min(y1,y2)+'" width="'+Math.abs(x2-x1)+'" height="'+Math.abs(y2-y1)+'" fill="'+fc+'" stroke="'+sc+'" stroke-width="'+sw+'"/>';}
    else if(g.kind==='circle'){const[cx,cy]=toPx(g.center[0],g.center[1]);out+='<circle cx="'+cx+'" cy="'+cy+'" r="'+(g.radius*ED.view.s)+'" fill="'+fc+'" stroke="'+sc+'" stroke-width="'+sw+'"/>';}
    else if(g.kind==='polyline'){out+='<polyline points="'+g.pts.map(p=>toPx(p[0],p[1]).join(',')).join(' ')+'" fill="'+fc+'" stroke="'+sc+'" stroke-width="'+sw+'"/>';}
    else if(g.kind==='arc'){out+='<polyline points="'+arcPts(g.start,g.mid,g.end).map(p=>toPx(p[0],p[1]).join(',')).join(' ')+'" fill="none" stroke="'+sc+'" stroke-width="'+sw+'"/>';}
    else if(g.kind==='text'){const[x,y]=toPx(g.x,g.y);out+='<text x="'+x+'" y="'+y+'" fill="'+(sel?EC.sel:EC.gtext)+'" font-size="'+Math.max(9,(g.text_size||1.27)*ED.view.s)+'" text-anchor="middle" dominant-baseline="middle">'+esc(g.text||'')+'</text>';}});
  // pins (inline stroke — an SVG <line> with no stroke is invisible)
  if(u)u.pins.forEach((p,i)=>{const sel=ED.sel&&ED.sel.type==='pin'&&ED.sel.idx===i;const[a,b]=pinSeg(p);const[ex,ey]=toPx(a[0],a[1]),[bx,by]=toPx(b[0],b[1]);
    out+='<line x1="'+ex+'" y1="'+ey+'" x2="'+bx+'" y2="'+by+'" stroke="'+(sel?EC.sel:EC.pin)+'" stroke-width="'+(sel?8:6)+'" stroke-linecap="round"/><circle cx="'+ex+'" cy="'+ey+'" r="4" fill="'+(sel?EC.sel:EC.pin)+'"/>';
    out+='<text x="'+((ex+bx)/2)+'" y="'+((ey+by)/2-4)+'" fill="'+EC.num+'" font-size="11" text-anchor="middle">'+esc(p.number)+'</text>';
    out+='<text x="'+bx+'" y="'+by+'" fill="'+EC.lbl+'" font-size="11" text-anchor="middle" dominant-baseline="middle">'+esc(p.name==='~'?'':p.name)+'</text>';});
  // selection handles
  handles().forEach(h=>{const[x,y]=toPx(h.x,h.y);out+='<rect x="'+(x-5)+'" y="'+(y-5)+'" width="10" height="10" fill="#fff" stroke="'+EC.handle+'" stroke-width="3"/>';});
  svg.innerHTML=out;}
function handles(){const el=selEl();if(!el)return [];const t=ED.sel.type;
  if(t==='pin')return [{x:el.x,y:el.y,role:'pos'}];
  if(t==='prop')return [{x:el.x,y:el.y,role:'pos'}];
  if(t==='gfx'){if(el.kind==='rectangle')return [{x:el.start[0],y:el.start[1],role:'start'},{x:el.end[0],y:el.end[1],role:'end'},{x:el.start[0],y:el.end[1],role:'sw'},{x:el.end[0],y:el.start[1],role:'ne'}];
    if(el.kind==='circle')return [{x:el.center[0],y:el.center[1],role:'center'},{x:el.center[0]+el.radius,y:el.center[1],role:'radius'}];
    if(el.kind==='arc')return [{x:el.start[0],y:el.start[1],role:'start'},{x:el.mid[0],y:el.mid[1],role:'mid'},{x:el.end[0],y:el.end[1],role:'end'}];
    if(el.kind==='polyline')return el.pts.map((p,i)=>({x:p[0],y:p[1],role:'v'+i}));
    if(el.kind==='text')return [{x:el.x,y:el.y,role:'pos'}];}return [];}

// ── unit / tools ──
$('edUnit').onchange=e=>{ED.unit=+e.target.value;ED.sel=null;edRender();};
$('edTools').querySelectorAll('[data-tool]').forEach(b=>b.onclick=()=>{ED.tool=b.dataset.tool;
  $('edTools').querySelectorAll('[data-tool]').forEach(x=>x.classList.toggle('on',x===b));});
$('edDel').onclick=()=>{if(!ED.sel)return;act(()=>{const u=ED.model.units[ED.unit];
  if(ED.sel.type==='pin')u.pins.splice(ED.sel.idx,1);else if(ED.sel.type==='gfx')u.graphics.splice(ED.sel.idx,1);
  else if(ED.sel.type==='prop'){const k=ED.model.properties[ED.sel.idx].key;if(k==='Reference'||k==='Value'){toast('cannot delete '+k,'warn');return;}ED.model.properties.splice(ED.sel.idx,1);}ED.sel=null;});};
$('edDup').onclick=()=>{const el=selEl();if(!el)return;act(()=>{const c=JSON.parse(JSON.stringify(el));delete c.id;const u=ED.model.units[ED.unit];
  if(ED.sel.type==='pin'){c.x=snap(c.x+GRIDMM*2);c.number=nextNum();u.pins.push(c);ED.sel={type:'pin',idx:u.pins.length-1};}
  else if(ED.sel.type==='gfx'){shiftGfx(c,GRIDMM*2,-GRIDMM*2);u.graphics.push(c);ED.sel={type:'gfx',idx:u.graphics.length-1};}
  else{c.x=snap(c.x+GRIDMM*2);ED.model.properties.push(c);ED.sel={type:'prop',idx:ED.model.properties.length-1};}});};
function nextNum(){const u=ED.model.units[ED.unit];let mx=0;ED.model.units.forEach(uu=>uu.pins.forEach(p=>{const n=parseInt(p.number);if(!isNaN(n))mx=Math.max(mx,n);}));return String(mx+1);}
function shiftGfx(g,dx,dy){if(g.kind==='rectangle'){g.start=[r4(g.start[0]+dx),r4(g.start[1]+dy)];g.end=[r4(g.end[0]+dx),r4(g.end[1]+dy)];}
  else if(g.kind==='circle')g.center=[r4(g.center[0]+dx),r4(g.center[1]+dy)];
  else if(g.kind==='polyline')g.pts=g.pts.map(p=>[r4(p[0]+dx),r4(p[1]+dy)]);
  else if(g.kind==='arc'){g.start=[r4(g.start[0]+dx),r4(g.start[1]+dy)];g.mid=[r4(g.mid[0]+dx),r4(g.mid[1]+dy)];g.end=[r4(g.end[0]+dx),r4(g.end[1]+dy)];}
  else if(g.kind==='text'){g.x=r4(g.x+dx);g.y=r4(g.y+dy);}}
function addAt(mm){const x=snap(mm[0]),y=snap(mm[1]),u=ED.model.units[ED.unit];const t=ED.tool;
  pushHistory();
  if(t==='pin'){u.pins.push({kind:'pin',etype:'passive',style:'line',x,y,rot:0,length:2.54,name:'~',number:nextNum(),hide:false});ED.sel={type:'pin',idx:u.pins.length-1};}
  else if(t==='rectangle'){u.graphics.push({kind:'rectangle',start:[x,y],end:[r4(x+5.08),r4(y-5.08)],stroke_width:0.254,fill:'none'});ED.sel={type:'gfx',idx:u.graphics.length-1};}
  else if(t==='circle'){u.graphics.push({kind:'circle',center:[x,y],radius:2.54,stroke_width:0.254,fill:'none'});ED.sel={type:'gfx',idx:u.graphics.length-1};}
  else if(t==='polyline'){u.graphics.push({kind:'polyline',pts:[[x,y],[r4(x+2.54),y],[r4(x+2.54),r4(y-2.54)]],stroke_width:0.254,fill:'none'});ED.sel={type:'gfx',idx:u.graphics.length-1};}
  else if(t==='arc'){u.graphics.push({kind:'arc',start:[r4(x-2.54),y],mid:[x,r4(y+2.54)],end:[r4(x+2.54),y],stroke_width:0.254,fill:'none'});ED.sel={type:'gfx',idx:u.graphics.length-1};}
  else if(t==='text'){u.graphics.push({kind:'text',text:'TEXT',x,y,rot:0,text_size:1.27,text_italic:false});ED.sel={type:'gfx',idx:u.graphics.length-1};}
  ED.dirty=true;ED.tool='select';$('edTools').querySelectorAll('[data-tool]').forEach(x=>x.classList.toggle('on',x.dataset.tool==='select'));edRender();}

// ── pointer interaction ──
(function(){const wrap=$('ecanvasWrap');let ptrs=new Map(),drag=null,pinch=null;
  function locMM(e){const r=wrap.getBoundingClientRect();return toMM(e.clientX-r.left,e.clientY-r.top);}
  wrap.addEventListener('pointerdown',e=>{wrap.setPointerCapture(e.pointerId);ptrs.set(e.pointerId,{x:e.clientX,y:e.clientY});
    if(ptrs.size===2){drag=null;const v=[...ptrs.values()];pinch={d:Math.hypot(v[0].x-v[1].x,v[0].y-v[1].y),s:ED.view.s,mx:(v[0].x+v[1].x)/2,my:(v[0].y+v[1].y)/2,ox:ED.view.ox,oy:ED.view.oy};return;}
    if(ED.tool!=='select'){addAt(locMM(e));drag=null;return;}
    const mm=locMM(e),HT=HTmm();
    // selected handles first
    if(ED.sel){for(const h of handles())if(d2(mm,[h.x,h.y])<HT){drag={mode:'handle',role:h.role,start:mm,orig:JSON.parse(JSON.stringify(selEl()))};pushHistory();return;}}
    const u=ED.model.units[ED.unit];
    for(let i=u.pins.length-1;i>=0;i--){const[a,b]=pinSeg(u.pins[i]);if(distSeg(mm,a,b)<HT){ED.sel={type:'pin',idx:i};drag={mode:'move',start:mm,orig:JSON.parse(JSON.stringify(u.pins[i]))};pushHistory();edRender();return;}}
    for(let i=u.graphics.length-1;i>=0;i--){if(hitGfx(u.graphics[i],mm)){ED.sel={type:'gfx',idx:i};drag={mode:'move',start:mm,orig:JSON.parse(JSON.stringify(u.graphics[i]))};pushHistory();edRender();return;}}
    for(let i=ED.model.properties.length-1;i>=0;i--){const p=ED.model.properties[i];if(!p.hide&&d2(mm,[p.x,p.y])<HT*1.6){ED.sel={type:'prop',idx:i};drag={mode:'move',start:mm,orig:JSON.parse(JSON.stringify(p))};pushHistory();edRender();return;}}
    ED.sel=null;drag={mode:'pan',lx:e.clientX,ly:e.clientY};edRender();});
  wrap.addEventListener('pointermove',e=>{if(!ptrs.has(e.pointerId))return;ptrs.set(e.pointerId,{x:e.clientX,y:e.clientY});
    if(pinch&&ptrs.size>=2){const v=[...ptrs.values()];const nd=Math.hypot(v[0].x-v[1].x,v[0].y-v[1].y);const k=nd/(pinch.d||1);
      const r=wrap.getBoundingClientRect();const cx=pinch.mx-r.left,cy=pinch.my-r.top;ED.view.s=Math.max(1,pinch.s*k);
      ED.view.ox=cx-(cx-pinch.ox)*k;ED.view.oy=cy-(cy-pinch.oy)*k;edRenderCanvas();return;}
    if(!drag)return;
    if(drag.mode==='pan'){ED.view.ox+=e.clientX-drag.lx;ED.view.oy+=e.clientY-drag.ly;drag.lx=e.clientX;drag.ly=e.clientY;edRenderCanvas();return;}
    const mm=locMM(e),dx=mm[0]-drag.start[0],dy=mm[1]-drag.start[1];
    if(drag.mode==='move')applyMove(drag.orig,dx,dy);
    else applyHandle(drag.role,drag.orig,mm);
    edRenderCanvas();});
  function end(e){ptrs.delete(e.pointerId);if(ptrs.size<2)pinch=null;
    if(drag&&drag.mode!=='pan'){ED.dirty=true;edRender();}drag=null;}
  wrap.addEventListener('pointerup',end);wrap.addEventListener('pointercancel',end);
})();
function applyMove(orig,dx,dy){const el=selEl();if(!el)return;const sx=snap(dx),sy=snap(dy);
  if(ED.sel.type==='pin'||ED.sel.type==='prop'){el.x=r4(orig.x+sx);el.y=r4(orig.y+sy);}
  else{const g=el;if(g.kind==='rectangle'){g.start=[r4(orig.start[0]+sx),r4(orig.start[1]+sy)];g.end=[r4(orig.end[0]+sx),r4(orig.end[1]+sy)];}
    else if(g.kind==='circle')g.center=[r4(orig.center[0]+sx),r4(orig.center[1]+sy)];
    else if(g.kind==='polyline')g.pts=orig.pts.map(p=>[r4(p[0]+sx),r4(p[1]+sy)]);
    else if(g.kind==='arc'){g.start=[r4(orig.start[0]+sx),r4(orig.start[1]+sy)];g.mid=[r4(orig.mid[0]+sx),r4(orig.mid[1]+sy)];g.end=[r4(orig.end[0]+sx),r4(orig.end[1]+sy)];}
    else if(g.kind==='text'){g.x=r4(orig.x+sx);g.y=r4(orig.y+sy);}}}
function applyHandle(role,orig,mm){const el=selEl();if(!el)return;const x=snap(mm[0]),y=snap(mm[1]);
  if(ED.sel.type==='pin'||ED.sel.type==='prop'||el.kind==='text'){el.x=x;el.y=y;return;}
  const g=el;if(g.kind==='rectangle'){if(role==='start')g.start=[x,y];else if(role==='end')g.end=[x,y];else if(role==='sw'){g.start[0]=x;g.end[1]=y;}else if(role==='ne'){g.end[0]=x;g.start[1]=y;}}
  else if(g.kind==='circle'){if(role==='center')g.center=[x,y];else g.radius=r4(Math.max(GRIDMM,d2(g.center,[x,y])));}
  else if(g.kind==='arc'){g[role]=[x,y];}
  else if(g.kind==='polyline'){const i=+role.slice(1);g.pts[i]=[x,y];}}

// ── inspector ──
function num(id,v,step){return '<input id="'+id+'" data-ed type="number" step="'+(step||GRIDMM)+'" value="'+v+'">';}
function sel(id,v,opts){return '<select id="'+id+'" data-ed>'+opts.map(o=>'<option'+(o===v?' selected':'')+'>'+o+'</option>').join('')+'</select>';}
function strokeFill(el){return '<div class="ed-g2"><div class="ed-f"><label>stroke mm</label>'+num('if_sw',el.stroke_width!=null?el.stroke_width:0.254,0.01)+'</div><div class="ed-f"><label>fill</label>'+sel('if_fill',el.fill||'none',FILLS)+'</div></div>';}
function edInspect(){const host=$('einspect'),el=selEl();
  if(!el){host.innerHTML='<div class="muted x">Nothing selected. Tap an element on the canvas, pick a tool to add one, or use the Symbol panel below.</div><div id="edSymPanel"></div>';edSymPanel();return;}
  let h='';const t=ED.sel.type;
  if(t==='pin'){h='<div class="ed-h">Pin</div><div class="ed-g2"><div class="ed-f"><label>number</label><input id="if_num" data-ed value="'+esc(el.number)+'"></div><div class="ed-f"><label>name</label><input id="if_name" data-ed value="'+esc(el.name)+'"></div></div>'+
    '<div class="ed-g2"><div class="ed-f"><label>electrical</label>'+sel('if_et',el.etype,ETYPES)+'</div><div class="ed-f"><label>style</label>'+sel('if_st',el.style||'line',PINSTYLES)+'</div></div>'+
    '<div class="ed-g3"><div class="ed-f"><label>x</label>'+num('if_x',el.x)+'</div><div class="ed-f"><label>y</label>'+num('if_y',el.y)+'</div><div class="ed-f"><label>rot</label>'+sel('if_rot',String(el.rot),["0","90","180","270"])+'</div></div>'+
    '<div class="ed-g2"><div class="ed-f"><label>length mm</label>'+num('if_len',el.length,0.01)+'</div><div class="ed-f"><label class="ed-chk"><input id="if_hide" data-ed type="checkbox"'+(el.hide?' checked':'')+'> hidden</label></div></div>';}
  else if(t==='prop'){h='<div class="ed-h">Property</div><div class="ed-f"><label>key</label><input id="if_key" data-ed value="'+esc(el.key)+'"'+((el.key==='Reference'||el.key==='Value')?' readonly':'')+'></div>'+
    '<div class="ed-f"><label>value</label><input id="if_val" data-ed value="'+esc(el.value)+'"></div>'+
    '<div class="ed-g3"><div class="ed-f"><label>x</label>'+num('if_x',el.x)+'</div><div class="ed-f"><label>y</label>'+num('if_y',el.y)+'</div><div class="ed-f"><label>size</label>'+num('if_size',el.size,0.001)+'</div></div>'+
    '<div class="ed-g2"><label class="ed-chk"><input id="if_it" data-ed type="checkbox"'+(el.italic?' checked':'')+'> italic</label><label class="ed-chk"><input id="if_hide" data-ed type="checkbox"'+(el.hide?' checked':'')+'> hidden</label></div>';}
  else if(el.kind==='rectangle'){h='<div class="ed-h">Rectangle</div><div class="ed-g2"><div class="ed-f"><label>x1</label>'+num('if_x1',el.start[0])+'</div><div class="ed-f"><label>y1</label>'+num('if_y1',el.start[1])+'</div><div class="ed-f"><label>x2</label>'+num('if_x2',el.end[0])+'</div><div class="ed-f"><label>y2</label>'+num('if_y2',el.end[1])+'</div></div>'+strokeFill(el);}
  else if(el.kind==='circle'){h='<div class="ed-h">Circle</div><div class="ed-g3"><div class="ed-f"><label>cx</label>'+num('if_cx',el.center[0])+'</div><div class="ed-f"><label>cy</label>'+num('if_cy',el.center[1])+'</div><div class="ed-f"><label>r</label>'+num('if_r',el.radius,0.01)+'</div></div>'+strokeFill(el);}
  else if(el.kind==='arc'){h='<div class="ed-h">Arc</div><div class="ed-g2"><div class="ed-f"><label>start x</label>'+num('if_sx',el.start[0])+'</div><div class="ed-f"><label>start y</label>'+num('if_sy',el.start[1])+'</div><div class="ed-f"><label>mid x</label>'+num('if_mx',el.mid[0])+'</div><div class="ed-f"><label>mid y</label>'+num('if_my',el.mid[1])+'</div><div class="ed-f"><label>end x</label>'+num('if_ex',el.end[0])+'</div><div class="ed-f"><label>end y</label>'+num('if_ey',el.end[1])+'</div></div>'+strokeFill(el);}
  else if(el.kind==='polyline'){h='<div class="ed-h">Polyline <span class="sp"></span><button class="x" id="if_addv">＋ pt</button></div>'+el.pts.map((p,i)=>'<div class="ed-g3 plrow"><div class="ed-f"><label>x'+i+'</label><input class="plx" data-ed type="number" step="'+GRIDMM+'" value="'+p[0]+'"></div><div class="ed-f"><label>y'+i+'</label><input class="ply" data-ed type="number" step="'+GRIDMM+'" value="'+p[1]+'"></div><div class="ed-f"><label>&nbsp;</label><button class="x pldel" data-i="'+i+'">✕</button></div></div>').join('')+strokeFill(el);}
  else if(el.kind==='text'){h='<div class="ed-h">Text</div><div class="ed-f"><label>text</label><input id="if_txt" data-ed value="'+esc(el.text||'')+'"></div><div class="ed-g3"><div class="ed-f"><label>x</label>'+num('if_x',el.x)+'</div><div class="ed-f"><label>y</label>'+num('if_y',el.y)+'</div><div class="ed-f"><label>size</label>'+num('if_size',el.text_size||1.27,0.001)+'</div></div><label class="ed-chk"><input id="if_it" data-ed type="checkbox"'+(el.text_italic?' checked':'')+'> italic</label>';}
  host.innerHTML=h+'<div id="edSymPanel"></div>';
  host.querySelectorAll('[data-ed]').forEach(inp=>inp.onchange=()=>{pushHistory();applyInspect();ED.dirty=true;edRender();});
  if($('if_addv'))$('if_addv').onclick=()=>act(()=>{const e=selEl();const last=e.pts[e.pts.length-1];e.pts.push([r4(last[0]+GRIDMM),last[1]]);});
  host.querySelectorAll('.pldel').forEach(b=>b.onclick=()=>act(()=>{const e=selEl();if(e.pts.length>2)e.pts.splice(+b.dataset.i,1);}));
  edSymPanel();}
function gnum(id){const e=$(id);return e?r4(parseFloat(e.value)||0):0;}
function gval(id){const e=$(id);return e?e.value:'';}
function gchk(id){const e=$(id);return e?e.checked:false;}
function applyInspect(){const el=selEl();if(!el)return;const t=ED.sel.type;
  if(t==='pin'){el.number=gval('if_num');el.name=gval('if_name')||'~';el.etype=gval('if_et');el.style=gval('if_st');el.x=snap(gnum('if_x'));el.y=snap(gnum('if_y'));el.rot=parseFloat(gval('if_rot'))||0;el.length=gnum('if_len');el.hide=gchk('if_hide');}
  else if(t==='prop'){if(el.key!=='Reference'&&el.key!=='Value')el.key=gval('if_key')||el.key;el.value=gval('if_val');el.x=snap(gnum('if_x'));el.y=snap(gnum('if_y'));el.size=gnum('if_size');el.italic=gchk('if_it');el.hide=gchk('if_hide');}
  else if(el.kind==='rectangle'){el.start=[snap(gnum('if_x1')),snap(gnum('if_y1'))];el.end=[snap(gnum('if_x2')),snap(gnum('if_y2'))];el.stroke_width=gnum('if_sw');el.fill=gval('if_fill');}
  else if(el.kind==='circle'){el.center=[snap(gnum('if_cx')),snap(gnum('if_cy'))];el.radius=gnum('if_r');el.stroke_width=gnum('if_sw');el.fill=gval('if_fill');}
  else if(el.kind==='arc'){el.start=[snap(gnum('if_sx')),snap(gnum('if_sy'))];el.mid=[snap(gnum('if_mx')),snap(gnum('if_my'))];el.end=[snap(gnum('if_ex')),snap(gnum('if_ey'))];el.stroke_width=gnum('if_sw');el.fill=gval('if_fill');}
  else if(el.kind==='polyline'){const xs=$('einspect').querySelectorAll('.plx'),ys=$('einspect').querySelectorAll('.ply');el.pts=[...xs].map((x,i)=>[snap(parseFloat(x.value)||0),snap(parseFloat(ys[i].value)||0)]);el.stroke_width=gnum('if_sw');el.fill=gval('if_fill');}
  else if(el.kind==='text'){el.text=gval('if_txt');el.x=snap(gnum('if_x'));el.y=snap(gnum('if_y'));el.text_size=gnum('if_size');el.text_italic=gchk('if_it');}}

// ── symbol property panel ──
function edSymPanel(){const host=$('edSymPanel');if(!host)return;
  let h='<div class="ed-h">Symbol properties <span class="sp"></span><button class="x" id="edAddProp">＋</button></div>';
  h+=ED.model.properties.map((p,i)=>'<div class="prow"><span class="pk" title="'+esc(p.key)+'">'+esc(p.key)+'</span><input data-pi="'+i+'" class="pval" value="'+esc(p.value)+'" placeholder="(value)"><label class="ed-chk"><input type="checkbox" class="phide" data-pi="'+i+'"'+(p.hide?' checked':'')+'>hide</label><button class="x psel" data-pi="'+i+'">✎</button></div>').join('');
  host.innerHTML=h;
  $('edAddProp').onclick=()=>act(()=>{const k=(prompt('Property key:','MPN')||'').trim();if(!k)return;ED.model.properties.push({key:k,value:'',x:0,y:0,rot:0,size:1.016,italic:true,hide:true});});
  host.querySelectorAll('.pval').forEach(inp=>inp.onchange=()=>{pushHistory();ED.model.properties[+inp.dataset.pi].value=inp.value;ED.dirty=true;edRenderCanvas();});
  host.querySelectorAll('.phide').forEach(c=>c.onchange=()=>{pushHistory();ED.model.properties[+c.dataset.pi].hide=c.checked;ED.dirty=true;edRenderCanvas();});
  host.querySelectorAll('.psel').forEach(b=>b.onclick=()=>{ED.sel={type:'prop',idx:+b.dataset.pi};edRender();});}

// ── save ──
$('edSave').onclick=edSave;
async function edSave(){if(!ED.model)return;setStatus('saving…');
  try{const res=await jpost('/api/symbol/save',ED.model);ED.dirty=false;
    showGround(res);toast('saved '+res.name+(res.warnings.length?' — '+res.warnings.length+' style note(s)':''),res.warnings.length?'warn':'ok');
    await openEditor(res.lib_id,true);setStatus('saved');}
  catch(e){setStatus('ready');
    if(/changed on disk/.test(e.message)){if(confirm('This symbol changed on disk since you opened it. Reload (your unsaved edits are lost)?'))openEditor(ED.libId);}
    else toast(e.message,'bad');}}
function showGround(res){const h=$('eground');let s='';
  if(res.warnings&&res.warnings.length)s+='<div class="note warn">style: '+res.warnings.map(esc).join(' · ')+'</div>';
  else s+='<div class="note ok">saved — passes house symbol-style gate</div>';
  if(res.svg)s+='<div class="ed-h">KiCad render (ground truth)</div>'+res.svg;
  h.innerHTML=s;const im=h.querySelector('svg');if(im){im.style.maxWidth='100%';im.style.background='#fff';}}

// editor keyboard: delete / undo / redo (only when editor active & not typing)
document.addEventListener('keydown',e=>{if(!$('view-editor').classList.contains('active')||$('edWorkspace').style.display==='none')return;
  const tag=(e.target.tagName||'').toLowerCase();if(tag==='input'||tag==='select'||tag==='textarea')return;
  if((e.key==='Delete'||e.key==='Backspace')&&ED.sel){$('edDel').onclick();e.preventDefault();}
  else if((e.ctrlKey||e.metaKey)&&e.key==='z'){e.shiftKey?$('edRedo').onclick():$('edUndo').onclick();e.preventDefault();}
  else if(e.key==='Escape'&&ED.sel){ED.sel=null;edRender();}});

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
