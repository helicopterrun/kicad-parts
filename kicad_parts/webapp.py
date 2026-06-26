"""webapp.py — the local parts-library web app (`kp web`).

Clones the kicad-bench sidecar's stdlib pattern (ThreadingHTTPServer + a closure-built
BaseHTTPRequestHandler + a lock-guarded _State), but adds POST handlers because this tool
*writes*: scaffold a symbol, attach a footprint, save/approve a catalog part, sync to a
project, register libraries. Read-modify-write is serialized under one lock; every file
write is atomic (see core.fsutil).
"""
from __future__ import annotations

import http.server
import json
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
                    return self._send(200, {"rows": catalog.load(), "mtime": catalog.mtime()})
                if path == "/api/catalog/mtime":
                    return self._send(200, {"mtime": catalog.mtime()})
                if path == "/api/standard":
                    return self._send(200, {"items": standard.with_coverage()})
                if path == "/api/projects":
                    return self._send(200, {"projects": _discover_projects()})
                return self._err(404, f"no route {path}")
            except Exception as e:  # noqa: BLE001
                return self._err(500, str(e))

        # -- POST --
        def do_POST(self):
            path = urllib.parse.urlparse(self.path).path
            body = self._body()
            try:
                with state.lock:
                    if path == "/api/scaffold":
                        return self._post_scaffold(body)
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
            lib_id = q.get("lib_id", "")
            try:
                svg = preview.export_sym_svg(lib_id)
            except Exception as e:  # noqa: BLE001
                return self._err(400, str(e))
            return self._send(200, svg, "image/svg+xml")

        def _preview_fp(self, q):
            fp_id = q.get("fp_id", "")
            try:
                svg = preview.export_fp_svg(fp_id)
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
            meta = body.get("meta") or {}
            pins = body.get("pins") or []
            r = scaffold.scaffold(meta, pins)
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
            from kicad_bench.core import footprints as fpmod
            src = fpmod.resolve_path(fp_id, {}, fpmod.system_footprint_dir())
            pad = fpmod.pad_count(src) if src else 0
            final = fp_id
            if copy and src:
                final = houselib.copy_footprint(fp_id, src)
            # if the symbol is a House symbol, stamp its Footprint property
            if symbol_lib_id.startswith("House:"):
                houselib.set_property(symbol_lib_id.split(":", 1)[1], "Footprint", final)
                state.invalidate()
            return self._send(200, {
                "fp_id": final, "pad_count": pad, "pin_count": pin_count,
                "match": (pad == pin_count) if pin_count else None,
            })

        def _post_catalog_save(self, body):
            row = dict(body.get("row") or {})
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


# ── the single-page UI (embedded CSS + vanilla JS; no framework) ────────────────
PAGE = r"""<!doctype html>
<html><head><meta charset="utf-8"><title>kicad-parts</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
:root{--bg:#16171a;--panel:#1f2125;--panel2:#26282d;--line:#33363c;--fg:#e6e7e9;
--dim:#9aa0a8;--accent:#5aa9ff;--ok:#46c46a;--warn:#e2b740;--bad:#e2685f}
*{box-sizing:border-box}
body{margin:0;font:14px/1.45 system-ui,Segoe UI,Roboto,sans-serif;background:var(--bg);color:var(--fg)}
header{display:flex;align-items:center;gap:12px;padding:10px 16px;border-bottom:1px solid var(--line);background:var(--panel)}
header h1{font-size:15px;margin:0;font-weight:600}
header .sp{flex:1}
.chip{font-size:12px;color:var(--dim);border:1px solid var(--line);border-radius:12px;padding:2px 10px}
button{font:inherit;background:var(--panel2);color:var(--fg);border:1px solid var(--line);border-radius:6px;padding:6px 11px;cursor:pointer}
button:hover{border-color:var(--accent)}
button.primary{background:var(--accent);color:#08203a;border-color:var(--accent);font-weight:600}
button.ghost{background:transparent}
button:disabled{opacity:.45;cursor:not-allowed}
input,select,textarea{font:inherit;background:#101113;color:var(--fg);border:1px solid var(--line);border-radius:6px;padding:6px 8px;width:100%}
.wrap{display:grid;grid-template-columns:1.1fr 1fr;gap:14px;padding:14px;align-items:start}
.card{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:12px}
.card h2{font-size:12px;text-transform:uppercase;letter-spacing:.06em;color:var(--dim);margin:0 0 10px}
.row{display:flex;gap:8px;align-items:center}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:8px}
.res{max-height:46vh;overflow:auto;margin-top:8px}
.hit{padding:7px 8px;border:1px solid transparent;border-radius:7px;cursor:pointer;display:flex;gap:8px;align-items:baseline}
.hit:hover{background:var(--panel2)}
.hit.sel{border-color:var(--accent);background:var(--panel2)}
.hit .id{font-weight:600;color:var(--accent)}
.hit .d{color:var(--dim);font-size:12px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.tag{font-size:10px;border-radius:6px;padding:1px 6px;border:1px solid var(--line);color:var(--dim)}
.tag.house{color:var(--warn);border-color:var(--warn)}
.tag.ok{color:var(--ok);border-color:var(--ok)}
.prev{background:#fafafa;border-radius:8px;min-height:120px;display:flex;align-items:center;justify-content:center;padding:8px}
.prev svg{max-width:100%;max-height:240px}
.muted{color:var(--dim)}
.slot{border:1px dashed var(--line);border-radius:8px;padding:8px;margin-bottom:8px}
.slot .lab{font-size:11px;color:var(--dim);text-transform:uppercase;letter-spacing:.05em}
label{font-size:11px;color:var(--dim);display:block;margin:6px 0 2px}
table.pins{width:100%;border-collapse:collapse;margin-top:6px}
table.pins th,table.pins td{border:1px solid var(--line);padding:3px;font-size:12px}
table.pins input,table.pins select{padding:3px}
.foot{display:flex;gap:8px;flex-wrap:wrap;margin-top:8px}
.note{font-size:12px;padding:6px 8px;border-radius:6px;margin-top:6px}
.note.ok{background:#13301c;color:var(--ok)} .note.bad{background:#321714;color:var(--bad)} .note.warn{background:#2e2710;color:var(--warn)}
.cat{max-height:30vh;overflow:auto}
.cat table{width:100%;border-collapse:collapse;font-size:12px}
.cat td,.cat th{border-bottom:1px solid var(--line);padding:4px 6px;text-align:left}
.board .col h2{display:flex;justify-content:space-between;align-items:center}
.cards{display:flex;flex-direction:column;gap:6px;min-height:40px}
.pcard{border:1px solid var(--line);border-radius:7px;padding:7px;background:var(--panel2)}
.pcard .t{font-weight:600}
.pcard .sub{color:var(--dim);font-size:12px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.pcard .acts{display:flex;gap:4px;flex-wrap:wrap;margin-top:5px;align-items:center}
.pcard .acts button,.pcard .acts select{padding:3px 7px;font-size:12px;width:auto}
.stdrow{display:flex;gap:8px;align-items:center;padding:3px 4px;border-bottom:1px solid var(--line);font-size:12px}
.stdrow .cov{width:92px;flex:none}
.cov.lib{color:var(--ok)} .cov.pipe{color:var(--warn)} .cov.none{color:var(--dim)}
dialog{background:var(--panel);color:var(--fg);border:1px solid var(--line);border-radius:10px;width:min(720px,92vw)}
dialog::backdrop{background:#000a}
.x{font-size:11px}
</style></head>
<body>
<header>
  <h1>kicad-parts</h1>
  <span class="chip" id="libchip">libraries…</span>
  <button class="ghost x" id="reglibs">Register stock + House libs</button>
  <span class="sp"></span>
  <span class="chip" id="status">ready</span>
</header>

<div class="wrap">
  <!-- LEFT: find / scaffold -->
  <div class="card">
    <h2>1 · Find a symbol</h2>
    <div class="row">
      <input id="q" placeholder="describe the part — e.g. 'ldo 3.3v sot-223', 'usb-c receptacle'">
      <button id="scaffoldBtn" title="No stock match? build one">+ Scaffold</button>
    </div>
    <div class="res" id="results"><div class="muted" style="padding:8px">Type to search 22.7k stock symbols + your House library.</div></div>
  </div>

  <!-- RIGHT: component being built -->
  <div class="card">
    <h2>Component being built</h2>

    <div class="slot">
      <div class="lab">Symbol</div>
      <div id="symSlot" class="muted">— none selected —</div>
      <div class="prev" id="symPrev" style="display:none"></div>
    </div>

    <div class="slot">
      <div class="lab">Footprint</div>
      <div class="row"><div id="fpSlot" class="muted" style="flex:1">— none —</div>
        <button class="x" id="suggestFp">Suggest</button>
        <button class="x" id="searchFp">Search</button></div>
      <div id="fpList" class="res" style="max-height:22vh"></div>
      <div class="prev" id="fpPrev" style="display:none"></div>
      <div id="fpCheck"></div>
    </div>

    <div class="slot">
      <div class="lab">Datasheet</div>
      <input id="m_datasheet" placeholder="URL or repo path (e.g. Datasheets/part.pdf)">
    </div>

    <div class="slot">
      <div class="lab">Metadata</div>
      <div class="grid2">
        <div><label>MPN *</label><input id="m_mpn"></div>
        <div><label>Manufacturer</label><input id="m_manufacturer"></div>
        <div><label>Value</label><input id="m_value"></div>
        <div><label>Package</label><input id="m_package"></div>
        <div><label>Function / role</label><input id="m_function"></div>
        <div><label>Category</label><input id="m_category"></div>
        <div><label>Keywords</label><input id="m_keywords"></div>
        <div><label>Notes (LCSC C#### here)</label><input id="m_notes"></div>
      </div>
    </div>

    <div class="foot">
      <button class="primary" id="saveBtn">Save to catalog</button>
      <span class="muted x" style="flex:1">→ lands in Workbench (or Wishlist if no symbol bound)</span>
    </div>
    <div id="saveNote"></div>
  </div>
</div>

<div class="wrap" style="grid-template-columns:1fr">
  <div class="card">
    <h2>Standard parts checklist <button class="x ghost" id="stdToggle">show</button></h2>
    <div id="stdPanel" class="cat" style="display:none">loading…</div>
  </div>
</div>

<div class="wrap board" style="grid-template-columns:1fr 1fr 1fr">
  <div class="card col">
    <h2>Wishlist <span class="muted x">want to build</span></h2>
    <div class="row" style="margin:0 0 6px">
      <input id="ideaDesc" placeholder="+ add idea (description)"><button class="x" id="addIdea">add</button>
    </div>
    <div class="cards" id="col-wishlist"></div>
  </div>
  <div class="card col"><h2>Workbench <span class="muted x">live-edit</span></h2><div class="cards" id="col-workbench"></div></div>
  <div class="card col"><h2>Library <span class="muted x">final</span></h2><div class="cards" id="col-library"></div></div>
</div>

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
    <table class="pins" id="pinTable">
      <thead><tr><th>#</th><th>name</th><th>type</th><th>side</th><th></th></tr></thead>
      <tbody></tbody>
    </table>
    <div class="foot">
      <button type="button" id="addPin">+ pin</button>
      <span class="sp" style="flex:1"></span>
      <button type="button" class="ghost" id="cancelScaffold">Cancel</button>
      <button type="button" class="primary" id="doScaffold">Generate</button>
    </div>
    <div id="scaffoldNote"></div>
  </form>
</dialog>

<script>
const $=id=>document.getElementById(id);
const esc=s=>(s==null?'':String(s)).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const ETYPES=["passive","input","output","bidirectional","power_in","power_out","tri_state","open_collector","open_emitter","no_connect","unspecified","free"];
let state={symbol:null,fp:null,pinCount:0};
const setStatus=t=>$('status').textContent=t;

async function jget(u){const r=await fetch(u);if(!r.ok)throw new Error((await r.json()).error||r.status);return r.json();}
async function jpost(u,b){const r=await fetch(u,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b)});const j=await r.json();if(!r.ok)throw new Error(j.error||r.status);return j;}

// --- search ---
let searchTimer;
$('q').addEventListener('input',()=>{clearTimeout(searchTimer);searchTimer=setTimeout(runSearch,180);});
async function runSearch(){
  const q=$('q').value.trim();
  if(!q){$('results').innerHTML='<div class="muted" style="padding:8px">Type to search.</div>';return;}
  setStatus('searching…');
  const {results}=await jget('/api/search?q='+encodeURIComponent(q));
  setStatus(results.length+' hits');
  $('results').innerHTML=results.map(r=>{
    const t=r.source==='house'?'<span class="tag house">House</span>':(r.approved?'<span class="tag ok">approved</span>':'');
    return `<div class="hit" data-id="${esc(r.lib_id)}" data-fpf="${esc(r.fp_filters)}" data-ds="${esc(r.datasheet)}" data-val="${esc(r.value)}">
      <span class="id">${esc(r.lib_id)}</span>${t}<span class="d">${esc(r.description)}</span></div>`;
  }).join('')||'<div class="muted" style="padding:8px">no matches — try Scaffold</div>';
  [...document.querySelectorAll('.hit')].forEach(el=>el.onclick=()=>selectSymbol(el));
}
async function selectSymbol(el){
  [...document.querySelectorAll('.hit')].forEach(h=>h.classList.remove('sel'));
  el.classList.add('sel');
  const id=el.dataset.id;
  state.symbol={lib_id:id,fp_filters:el.dataset.fpf};
  $('symSlot').innerHTML=`<b class="id" style="color:var(--accent)">${esc(id)}</b>`;
  if(el.dataset.ds) $('m_datasheet').value=el.dataset.ds;
  if(el.dataset.val&&!$('m_value').value) $('m_value').value=el.dataset.val;
  await showSymPreview(id);
}
async function showSymPreview(id){
  const p=$('symPrev');p.style.display='flex';p.innerHTML='<span class="muted">rendering…</span>';
  try{const r=await fetch('/preview/sym.svg?lib_id='+encodeURIComponent(id));p.innerHTML=await r.text();}
  catch(e){p.innerHTML='<span class="muted">no preview</span>';}
}

// --- footprints ---
$('suggestFp').onclick=async()=>{
  if(!state.symbol)return alert('select a symbol first');
  const {results,from}=await jget('/api/footprints?for='+encodeURIComponent(state.symbol.lib_id));
  renderFpList(results,from);
};
$('searchFp').onclick=async()=>{
  const q=prompt('search footprints:');if(!q)return;
  const {results}=await jget('/api/footprints?q='+encodeURIComponent(q));
  renderFpList(results,'search');
};
function renderFpList(results,from){
  $('fpList').innerHTML=(results.length?`<div class="muted x" style="padding:3px">from ${from}</div>`:'<div class="muted" style="padding:6px">none</div>')+
    results.map(f=>`<div class="hit" data-fp="${esc(f)}"><span class="id">${esc(f)}</span></div>`).join('');
  [...$('fpList').querySelectorAll('.hit')].forEach(el=>el.onclick=()=>chooseFp(el.dataset.fp));
}
async function chooseFp(fp){
  state.fp=fp;
  $('fpSlot').innerHTML=`<b class="id" style="color:var(--accent)">${esc(fp)}</b>`;
  const p=$('fpPrev');p.style.display='flex';p.innerHTML='<span class="muted">rendering…</span>';
  try{const r=await fetch('/preview/fp.svg?fp_id='+encodeURIComponent(fp));p.innerHTML=await r.text();}
  catch(e){p.innerHTML='<span class="muted">no preview</span>';}
  // pad/pin check (house symbols know their pin count)
  const copy=state.symbol&&state.symbol.lib_id.startsWith('House:');
  const res=await jpost('/api/footprint/attach',{fp_id:fp,symbol_lib_id:state.symbol?.lib_id||'',copy:copy,pin_count:state.pinCount});
  state.fp=res.fp_id;$('fpSlot').innerHTML=`<b class="id" style="color:var(--accent)">${esc(res.fp_id)}</b>`;
  if(res.match===null) $('fpCheck').innerHTML=`<div class="note warn">${res.pad_count} pads (no pin count to compare)</div>`;
  else $('fpCheck').innerHTML=`<div class="note ${res.match?'ok':'bad'}">${res.pad_count} pads vs ${res.pin_count} pins — ${res.match?'match ✓':'MISMATCH ✗'}</div>`;
}

// --- scaffold dialog ---
function pinRow(){const tb=$('pinTable').querySelector('tbody');const tr=document.createElement('tr');
  tr.innerHTML=`<td><input class="pn" style="width:46px"></td><td><input class="pnm"></td>
   <td><select class="pet">${ETYPES.map(e=>`<option>${e}</option>`).join('')}</select></td>
   <td><select class="psd"><option value="">auto</option><option>L</option><option>R</option><option>T</option><option>B</option></select></td>
   <td><button type="button" class="x">✕</button></td>`;
  tr.querySelector('button').onclick=()=>tr.remove();tb.appendChild(tr);}
$('addPin').onclick=pinRow;
$('scaffoldBtn').onclick=()=>{const tb=$('pinTable').querySelector('tbody');tb.innerHTML='';pinRow();pinRow();$('s_name').value='';$('scaffoldNote').innerHTML='';$('scaffoldDlg').showModal();};
$('cancelScaffold').onclick=()=>$('scaffoldDlg').close();
$('doScaffold').onclick=async()=>{
  const pins=[...$('pinTable').querySelectorAll('tbody tr')].map(tr=>({
    number:tr.querySelector('.pn').value.trim(),name:tr.querySelector('.pnm').value.trim(),
    etype:tr.querySelector('.pet').value,side:tr.querySelector('.psd').value})).filter(p=>p.number);
  const meta={name:$('s_name').value.trim(),ref_prefix:$('s_ref').value.trim()||'U',
    value:$('s_value').value.trim(),description:$('s_desc').value.trim(),fp_filters:$('s_fpf').value.trim()};
  if(!meta.name)return $('scaffoldNote').innerHTML='<div class="note bad">name required</div>';
  try{
    const r=await jpost('/api/scaffold',{meta,pins});
    $('scaffoldNote').innerHTML=`<div class="note ok">created ${esc(r.lib_id)} (${r.pin_count} pins)</div>`+
      (r.style_issues.length?`<div class="note warn">${r.style_issues.map(esc).join('<br>')}</div>`:'');
    state.symbol={lib_id:r.lib_id,fp_filters:meta.fp_filters};state.pinCount=r.pin_count;
    $('symSlot').innerHTML=`<b class="id" style="color:var(--accent)">${esc(r.lib_id)}</b> <span class="tag house">House</span>`;
    if(!$('m_value').value)$('m_value').value=meta.value;
    if(meta.fp_filters&&!$('m_keywords').value)$('m_keywords').value='';
    await showSymPreview(r.lib_id);
    setTimeout(()=>$('scaffoldDlg').close(),700);
    runSearch();
  }catch(e){$('scaffoldNote').innerHTML=`<div class="note bad">${esc(e.message)}</div>`;}
};

// --- save (lands in Workbench/Wishlist; board cards drive the rest) ---
function buildRow(){
  return {mpn:$('m_mpn').value.trim(),manufacturer:$('m_manufacturer').value.trim(),
    value:$('m_value').value.trim(),package:$('m_package').value.trim(),
    function:$('m_function').value.trim(),category:$('m_category').value.trim(),
    kp_keywords:$('m_keywords').value.trim(),notes:$('m_notes').value.trim(),
    datasheet:$('m_datasheet').value.trim(),datasheet_path:$('m_datasheet').value.trim(),
    lib_id:state.symbol?.lib_id||'',fp_id:state.fp||'',
    lifecycle_status:'active',preferred_distributor:'lcsc'};
}
$('saveBtn').onclick=async()=>{
  const row=buildRow();
  if(!row.lib_id && !row.mpn && !row.function)return note('saveNote','bad','bind a symbol or add some detail first');
  try{const r=await jpost('/api/catalog/save',{row});
    note('saveNote','ok',`saved ${r.id} → ${r.stage}`);loadBoard();loadStandard();}
  catch(e){note('saveNote','bad',e.message);}
};
function note(id,cls,msg){$(id).innerHTML=`<div class="note ${cls}">${esc(msg)}</div>`;}

// --- kanban board ---
let PROJECTS=[],BOARD={},lastCatMtime=null,polling=false;
async function loadProjects(){const {projects}=await jget('/api/projects');PROJECTS=projects;}
function projOptions(){return '<option value="">project…</option>'+PROJECTS.map(p=>`<option value="${esc(p.path)}">${esc(p.name)}</option>`).join('');}
const NEXT={wishlist:'workbench',workbench:'library'},PREV={workbench:'wishlist',library:'workbench'};
function lbl(r){return esc(r.mpn||r.lib_id||r.function||r.id);}
function card(r,st){
  const back = st!=='wishlist'?`<button data-act="back" data-id="${esc(r.id)}" title="move back">←</button>`:'';
  const fwd  = st!=='library'?`<button data-act="fwd" data-id="${esc(r.id)}" title="move forward">→</button>`:'';
  let acts='';
  if(st==='wishlist') acts=`<button data-act="build" data-id="${esc(r.id)}" data-lib="${esc(r.lib_id)}" data-mpn="${esc(r.mpn)}" data-fn="${esc(r.function)}">Build</button>`;
  if(st==='workbench') acts=`<button data-act="promote" data-id="${esc(r.id)}">Promote ▸ Library</button>`;
  if(st==='library') acts=`<select class="psel" data-id="${esc(r.id)}">${projOptions()}</select><button data-act="sync" data-id="${esc(r.id)}">Sync</button>`;
  return `<div class="pcard"><div class="t">${lbl(r)}</div>
    <div class="sub">${esc(r.lib_id||'no symbol')}${r.fp_id?(' · '+esc(r.fp_id)):''}</div>
    <div class="acts">${back}${fwd}${acts}</div><div class="cn" id="cn-${esc(r.id)}"></div></div>`;
}
async function loadBoard(){
  const {rows,mtime}=await jget('/api/catalog');
  lastCatMtime=mtime;
  BOARD={};const cols={wishlist:[],workbench:[],library:[]};
  rows.forEach(r=>{BOARD[r.id]=r.stage;(cols[r.stage]||cols.wishlist).push(r);});
  for(const st of ['wishlist','workbench','library'])
    $('col-'+st).innerHTML=cols[st].map(r=>card(r,st)).join('')||'<div class="muted x" style="padding:6px">—</div>';
  document.querySelectorAll('.pcard [data-act]').forEach(b=>b.onclick=()=>cardAction(b));
}
function sel(id){return document.querySelector('.psel[data-id="'+id.replace(/"/g,'\\"')+'"]');}
async function cardAction(b){
  const id=b.dataset.id,act=b.dataset.act;
  if(act==='fwd')      await move(id,NEXT[BOARD[id]]);
  else if(act==='back')await move(id,PREV[BOARD[id]]);
  else if(act==='promote'){
    const r=await jpost('/api/catalog/promote',{id});
    if(r.ok){loadBoard();loadStandard();}
    else $('cn-'+id).innerHTML=`<div class="note bad">missing: ${r.missing.map(esc).join(', ')}</div>`;
  }
  else if(act==='sync'){
    const p=sel(id)?sel(id).value:'';
    if(!p)return $('cn-'+id).innerHTML='<div class="note warn">pick a project</div>';
    const r=await jpost('/api/sync',{id,project:p});
    $('cn-'+id).innerHTML=`<div class="note ${r.ok?'ok':'bad'}">${esc(r.message)}</div>`;
  }
  else if(act==='build') buildFromWishlist(b.dataset);
}
async function move(id,stage){if(!stage)return;await jpost('/api/catalog/stage',{id,stage});loadBoard();loadStandard();}
function buildFromWishlist(d){
  if(d.lib){state.symbol={lib_id:d.lib,fp_filters:''};$('symSlot').innerHTML=`<b class="id" style="color:var(--accent)">${esc(d.lib)}</b>`;showSymPreview(d.lib);}
  if(d.mpn)$('m_mpn').value=d.mpn;
  if(d.fn&&!$('m_function').value)$('m_function').value=d.fn;
  window.scrollTo({top:0,behavior:'smooth'});
  note('saveNote','warn','loaded from Wishlist — bind/scaffold a symbol + footprint, fill metadata, then Save (→ Workbench)');
}
$('addIdea').onclick=async()=>{const d=$('ideaDesc').value.trim();if(!d)return;await jpost('/api/wishlist/add',{description:d});$('ideaDesc').value='';loadBoard();};

// --- standard-parts checklist ---
$('stdToggle').onclick=()=>{const p=$('stdPanel');const show=p.style.display==='none';p.style.display=show?'block':'none';$('stdToggle').textContent=show?'hide':'show';if(show)loadStandard();};
async function loadStandard(){
  if($('stdPanel').style.display==='none')return;
  const {items}=await jget('/api/standard');
  $('stdPanel').innerHTML=items.map(e=>{
    let cov,cls;
    if(e.stage==='library'){cov='✓ in Library';cls='lib';}
    else if(e.stage){cov='◐ '+e.stage;cls='pipe';}
    else{cov='○ not added';cls='none';}
    const btn=e.in_catalog?'':`<button class="x" data-std="${esc(e.id)}">→ Wishlist</button>`;
    return `<div class="stdrow"><span class="cov ${cls}">${cov}</span><b>${esc(e.name)}</b> <span class="muted">${esc(e.lib_id)}</span><span style="flex:1"></span>${btn}</div>`;
  }).join('');
  $('stdPanel').querySelectorAll('[data-std]').forEach(b=>b.onclick=async()=>{await jpost('/api/standard/add',{id:b.dataset.std});loadStandard();loadBoard();});
}

$('reglibs').onclick=async()=>{setStatus('registering libs…');await jpost('/api/libtable/register',{stock:true});setStatus('libs registered');};
$('libchip').textContent='libraries: ready';

// auto-refresh: poll the catalog mtime; reload the board only when it actually changes
// (CLI edits, the advisor, or another tab). Inline card notes survive — promote-fail and
// sync don't write catalog.csv, so they never trigger a reload.
async function pollBoard(){
  if(document.hidden||polling)return; polling=true;
  try{const {mtime}=await jget('/api/catalog/mtime');
    if(lastCatMtime!==null && mtime!==lastCatMtime){await loadBoard();if($('stdPanel').style.display!=='none')await loadStandard();}
  }catch(e){}finally{polling=false;}
}
setInterval(pollBoard,3000);

loadProjects().then(loadBoard);
</script>
</body></html>
"""
