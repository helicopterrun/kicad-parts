"""bomweb.py — the BOM builder web app (`kp bom-web`).

Clones the `kp web` stdlib pattern (ThreadingHTTPServer + a closure-built
BaseHTTPRequestHandler + a lock-guarded state) so the base install stays
dependency-free. All data operations live in `bom.py`; this file is the HTTP
surface + the single-page vanilla-JS UI (the `PAGE` string). Read-modify-write is
serialized under one lock; every file write is atomic (see bom.save_project).
"""
from __future__ import annotations

import http.server
import json
import threading
import urllib.parse

from . import bom


def _make_handler(lock: threading.RLock):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):  # quiet
            pass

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

        def _csv(self, text, filename):
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            data = text.encode()
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            try:
                self.wfile.write(data)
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

        def _require(self, slug):
            project = bom.load_project(slug)
            if project is None:
                self._err(404, f"no BOM project '{slug}'")
                return None
            return project

        # -- GET --
        def do_GET(self):
            path = urllib.parse.urlparse(self.path).path
            q = self._q()
            try:
                if path in ("/", "/index.html"):
                    return self._send(200, PAGE, "text/html; charset=utf-8")
                if path == "/api/schema":
                    return self._send(200, {
                        "core_fields": [_fld(f) for f in bom.CORE_FIELDS],
                        "advanced_fields": [_fld(f) for f in bom.ADVANCED_FIELDS],
                        "validation_lists": bom.VALIDATION_LISTS,
                        "master_columns": bom.MASTER_BOM_COLUMNS,
                        "config_defaults": bom.CONFIG_DEFAULTS,
                    })
                if path == "/api/projects":
                    return self._send(200, {"projects": bom.list_projects()})
                if path == "/api/project":
                    project = self._require(q.get("slug", ""))
                    if project is None:
                        return None
                    cfg = project["config"]
                    return self._send(200, {
                        "slug": project["slug"], "config": cfg,
                        "items": [bom.item_public(cfg, it) for it in project["items"]],
                        "rollup": bom.rollup(cfg, project["items"]),
                    })
                if path == "/export/master.csv":
                    project = self._require(q.get("slug", ""))
                    if project is None:
                        return None
                    return self._csv(bom.master_csv(project), f"{project['slug']}_master_bom.csv")
                if path == "/export/approved_parts.csv":
                    project = self._require(q.get("slug", ""))
                    if project is None:
                        return None
                    return self._csv(bom.approved_parts_csv(project),
                                     f"{project['slug']}_approved_parts.csv")
                if path == "/export/bom.json":
                    project = self._require(q.get("slug", ""))
                    if project is None:
                        return None
                    return self._send(200, bom.export_json(project))
                return self._err(404, f"no route {path}")
            except Exception as e:  # noqa: BLE001
                return self._err(500, str(e))

        # -- POST --
        def do_POST(self):
            path = urllib.parse.urlparse(self.path).path
            body = self._body()
            try:
                with lock:
                    if path == "/api/projects":
                        project = bom.new_project(body.get("config", body))
                        return self._send(200, {"ok": True, "slug": project["slug"]})
                    if path == "/api/project/config":
                        bom.update_config(body["slug"], body.get("config", {}))
                        return self._send(200, {"ok": True})
                    if path == "/api/project/delete":
                        bom.delete_project(body["slug"])
                        return self._send(200, {"ok": True})
                    if path == "/api/item":
                        slug = body.pop("slug")
                        item_id = body.pop("id", None)
                        if item_id in (None, "", 0):
                            item = bom.add_item(slug, body)
                        else:
                            item = bom.update_item(slug, int(item_id), body)
                        return self._send(200, {"ok": True, "item": item})
                    if path == "/api/item/delete":
                        bom.delete_item(body["slug"], int(body["id"]))
                        return self._send(200, {"ok": True})
                    if path == "/api/import":
                        added = bom.import_kicad(body["slug"], body.get("csv_text", ""))
                        return self._send(200, {"ok": True, "added": added})
                    return self._err(404, f"no route {path}")
            except ValueError as e:
                return self._err(400, str(e))
            except KeyError as e:
                return self._err(404, str(e))
            except Exception as e:  # noqa: BLE001
                return self._err(500, str(e))

    return Handler


def _fld(f) -> dict:
    return {"header": f.header, "key": f.key, "kind": f.kind,
            "input": f.input, "options": f.options}


def serve(host: str = "127.0.0.1", port: int = 8781) -> int:
    lock = threading.RLock()
    httpd = http.server.ThreadingHTTPServer((host, port), _make_handler(lock))
    print(f"kicad-parts BOM builder → http://{host}:{port}   (Ctrl-C to stop)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    return 0


# ── the single-page UI (embedded CSS + vanilla JS; no framework, no build step) ──
PAGE = r"""<!doctype html>
<html><head><meta charset="utf-8"><title>kicad-parts · BOM builder</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
:root{--bg:#16171a;--panel:#1f2125;--panel2:#26282d;--line:#33363c;--fg:#e6e7e9;
--dim:#9aa0a8;--accent:#5aa9ff;--ok:#46c46a;--warn:#e2b740;--bad:#e2685f}
*{box-sizing:border-box}
body{margin:0;font:14px/1.45 system-ui,Segoe UI,Roboto,sans-serif;background:var(--bg);color:var(--fg)}
header{display:flex;align-items:center;gap:12px;padding:8px 16px;border-bottom:1px solid var(--line);background:var(--panel);position:sticky;top:0;z-index:30;flex-wrap:wrap}
header h1{font-size:15px;margin:0;font-weight:600}
header .sp{flex:1}
main{padding:14px 16px;max-width:1500px;margin:0 auto}
button,a.btn{font:inherit;background:var(--panel2);color:var(--fg);border:1px solid var(--line);border-radius:6px;padding:6px 11px;cursor:pointer;text-decoration:none;display:inline-block}
button:hover,a.btn:hover{border-color:var(--accent)}
button.primary{background:var(--accent);color:#08203a;border-color:var(--accent);font-weight:600}
button.danger{background:transparent;border-color:var(--bad);color:var(--bad)}
button:disabled{opacity:.4;cursor:not-allowed}
input,select,textarea{font:inherit;background:#101113;color:var(--fg);border:1px solid var(--line);border-radius:6px;padding:6px 8px;width:100%}
label{font-size:11px;color:var(--dim);display:block;margin:6px 0 2px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:14px;margin-bottom:14px}
.card h2{font-size:12px;text-transform:uppercase;letter-spacing:.06em;color:var(--dim);margin:0 0 10px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:8px 12px}
.muted{color:var(--dim)}
.row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.chips{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:14px}
.chip{background:var(--panel);border:1px solid var(--line);border-radius:9px;padding:8px 12px;min-width:120px}
.chip .k{font-size:10px;text-transform:uppercase;letter-spacing:.05em;color:var(--dim)}
.chip .v{font-size:19px;font-weight:600;font-variant-numeric:tabular-nums}
details.adv{margin-top:8px} details.adv>summary{cursor:pointer;color:var(--dim);font-size:12px;padding:6px 0}
details.adv>summary:hover{color:var(--fg)}
table{width:100%;border-collapse:collapse;font-size:13px}
th{text-align:left;padding:7px 9px;background:var(--panel2);color:var(--dim);border-bottom:1px solid var(--line);font-weight:600;white-space:nowrap}
td{padding:7px 9px;border-bottom:1px solid var(--line);font-variant-numeric:tabular-nums;white-space:nowrap}
tr:hover td{background:var(--panel2)}
tr.dnp td{opacity:.5}
.tablewrap{overflow-x:auto}
.tag{display:inline-block;font-size:10px;border-radius:6px;padding:1px 7px;border:1px solid var(--line);color:var(--dim);text-transform:uppercase;letter-spacing:.03em}
.tag.ok{color:var(--ok);border-color:var(--ok)} .tag.warn{color:var(--warn);border-color:var(--warn)}
.tag.bad{color:var(--bad);border-color:var(--bad)}
.linkbtn{background:none;border:0;color:var(--accent);cursor:pointer;font-size:12px;padding:2px 5px}
.linkbtn.bad{color:var(--bad)}
.toolbar{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:14px}
.toolbar .lbl{font-size:11px;text-transform:uppercase;letter-spacing:.05em;color:var(--dim)}
textarea{font-family:ui-monospace,monospace;font-size:12px;resize:vertical}
.hint{color:var(--dim);font-size:12px;line-height:1.5;margin:8px 0}
code{background:#101113;padding:1px 5px;border-radius:4px;font-family:ui-monospace,monospace;font-size:12px}
#toast{position:fixed;bottom:16px;right:16px;background:var(--panel2);border:1px solid var(--line);border-radius:8px;padding:10px 14px;font-size:13px;opacity:0;transition:.2s;pointer-events:none}
#toast.show{opacity:1} #toast.bad{border-color:var(--bad)} #toast.ok{border-color:var(--ok)}
</style></head><body>
<header>
  <h1>kicad-parts · BOM builder</h1>
  <label style="margin:0">project&nbsp;
    <select id="proj-select" style="width:auto;display:inline-block"></select>
  </label>
  <button id="new-toggle">+ New project</button>
  <span class="sp"></span>
  <span class="muted x" id="lib-chip"></span>
</header>
<main>
  <div id="new-panel" class="card" style="display:none">
    <h2>New project</h2>
    <form id="new-form" class="grid"></form>
    <div class="row" style="margin-top:10px"><button class="primary" id="new-create">Create project</button></div>
  </div>

  <div id="empty" class="card muted" style="display:none">
    No BOM project selected. Pick one above, or create a new one.
  </div>

  <div id="builder" style="display:none">
    <div class="chips" id="rollup"></div>

    <div class="toolbar">
      <span class="lbl">Hand off:</span>
      <a class="btn" id="dl-master">Master BOM CSV</a>
      <a class="btn" id="dl-approved">approved_parts.csv</a>
      <a class="btn" id="dl-json" target="_blank" rel="noopener">JSON</a>
      <button id="imp-toggle">Import KiCad CSV</button>
      <button id="cfg-toggle">Build config</button>
    </div>

    <div id="cfg-panel" class="card" style="display:none">
      <h2>Build configuration</h2>
      <form id="cfg-form" class="grid"></form>
      <div class="row" style="margin-top:10px">
        <button class="primary" id="cfg-save">Save config</button>
        <button class="danger" id="proj-delete">Delete project</button>
      </div>
    </div>

    <div id="imp-panel" class="card" style="display:none">
      <h2>Import a KiCad grouped-BOM CSV</h2>
      <p class="hint">Paste a KiCad CSV export with columns
        <code>Id, Designator, Footprint, Quantity, Designation, Supplier and ref</code>.
        Each row seeds a line (category inferred from the designator); enrich each afterwards.</p>
      <textarea id="imp-csv" rows="7" placeholder="Id,Designator,Footprint,Quantity,Designation,Supplier and ref&#10;1,C33,C_0402_1005Metric,1,22pF NP0,"></textarea>
      <div class="row" style="margin-top:10px"><button class="primary" id="imp-run">Import rows</button></div>
    </div>

    <div class="card">
      <h2>Add a part <span id="edit-tag" class="tag" style="display:none"></span></h2>
      <form id="item-form">
        <input type="hidden" id="item-id">
        <div class="grid" id="core-fields"></div>
        <details class="adv"><summary>Advanced fields (all remaining Master-BOM columns)</summary>
          <div class="grid" id="adv-fields" style="margin-top:8px"></div>
        </details>
        <div class="row" style="margin-top:12px">
          <button class="primary" id="item-submit">Add part</button>
          <button type="button" id="item-cancel" style="display:none">Cancel edit</button>
        </div>
      </form>
    </div>

    <div class="card">
      <h2>Line items <span class="muted" id="item-count"></span></h2>
      <div class="tablewrap"><table id="items"><thead><tr>
        <th>#</th><th>Designator</th><th>Qty</th><th>Category</th><th>Value</th><th>MPN</th>
        <th>Manufacturer</th><th>Dist / DPN</th><th>Unit</th><th>Buy</th><th>Ext</th>
        <th>Lifecycle</th><th>Review</th><th></th>
      </tr></thead><tbody id="items-body"></tbody></table></div>
      <div class="muted" id="items-empty" style="display:none;padding:14px">
        No line items yet. Add a part above or import a KiCad CSV.</div>
    </div>
  </div>
</main>
<div id="toast"></div>
<script>
const $=id=>document.getElementById(id);
let SCHEMA=null, SLUG=null, ITEMS=[];
function esc(v){if(v==null)return"";return String(v).replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));}
function money(v){if(v==null||v==="")return"—";const n=Number(v);return isNaN(n)?esc(v):n.toFixed(2);}
function toast(m,cls){const t=$("toast");t.textContent=m;t.className="show "+(cls||"");setTimeout(()=>t.className="",2200);}
async function api(method,url,body){
  const o={method,headers:{}};if(body!==undefined){o.headers["Content-Type"]="application/json";o.body=JSON.stringify(body);}
  const r=await fetch(url,o);let d=null;try{d=await r.json();}catch(e){}
  if(!r.ok)throw new Error(d&&d.error?d.error:r.statusText);return d;}

function fieldInput(f,prefix){
  const name=prefix+f.key;
  if(f.input==="select"){const opts=(SCHEMA.validation_lists[f.options]||[]);
    return`<select id="${name}" data-key="${f.key}"><option value=""></option>`+
      opts.map(o=>`<option value="${esc(o)}">${esc(o)}</option>`).join("")+`</select>`;}
  const type=f.input==="number"?"number":"text";
  const step=f.input==="number"?' step="any"':"";
  return`<input id="${name}" data-key="${f.key}" type="${type}"${step}>`;
}
function renderFields(container,fields,prefix){
  container.innerHTML=fields.map(f=>`<label>${esc(f.header)}${fieldInput(f,prefix)}</label>`).join("");
}
function configFields(){
  return[["project_name","Project name","text"],["board_name","Board / assembly","text"],
    ["pcb_revision","PCB revision","text"],["bom_revision","BOM revision","text"],
    ["build_quantity","Build quantity","number"],["attrition_pct","Default attrition %","number"],
    ["currency","Currency","currency"],["assembly_vendor","Assembly vendor","text"],
    ["assembly_method_default","Assembly method","assembly_method"],["owner","Owner","text"],
    ["source_cad_tool","Source CAD tool","text"],["notes","Notes","text"]];
}
function renderConfigForm(form,cfg,prefix){
  form.innerHTML=configFields().map(([k,lbl,t])=>{
    let inp;
    if(t==="currency"||t==="assembly_method"){const opts=SCHEMA.validation_lists[t]||[];
      inp=`<select id="${prefix}${k}" data-key="${k}">`+opts.map(o=>`<option value="${esc(o)}">${esc(o)}</option>`).join("")+`</select>`;}
    else inp=`<input id="${prefix}${k}" data-key="${k}" type="${t==="number"?"number":"text"}"${t==="number"?' step="any"':""}>`;
    return`<label>${lbl}${inp}</label>`;
  }).join("");
  if(cfg)configFields().forEach(([k])=>{const el=$(prefix+k);if(el)el.value=cfg[k]==null?"":cfg[k];});
}
function collect(prefix,keys){const o={};keys.forEach(k=>{const el=$(prefix+k);if(el&&el.value!=="")o[k]=el.value;});return o;}

// ---- project list ----
async function loadProjects(sel){
  const{projects}=await api("GET","/api/projects");
  const s=$("proj-select");
  s.innerHTML=`<option value="">—</option>`+projects.map(p=>`<option value="${esc(p.slug)}">${esc(p.config.project_name||p.slug)} (${p.item_count})</option>`).join("");
  if(sel){s.value=sel;}
}

// ---- builder ----
function reviewClass(s){if(s==="Approved")return"ok";if(s==="Rejected"||s==="Blocked")return"bad";
  if(s==="Needs Review"||s==="Unchecked"||!s)return"warn";return"";}
function renderRollup(r){
  const cards=[["Populated",r.populated_lines],["Missing MPN",r.missing_mpn_lines],
    ["Missing DPN",r.missing_dpn_lines],["Needs review",r.needs_review_lines],
    ["High/crit risk",r.high_risk_lines],["Cost / assy",money(r.estimated_cost_per_assembly)+" "+r.currency],
    ["Ext buy cost",money(r.estimated_extended_buy_cost)+" "+r.currency]];
  $("rollup").innerHTML=cards.map(([k,v])=>`<div class="chip"><div class="k">${esc(k)}</div><div class="v">${esc(v)}</div></div>`).join("");
}
function renderItems(){
  const inst=p=>["YES","OPT","VAR"].includes((p||"").toUpperCase());
  const b=$("items-body");b.innerHTML="";
  ITEMS.forEach(it=>{
    const tr=document.createElement("tr");if(!inst(it.populate))tr.className="dnp";
    const dist=[it.preferred_distributor,it.preferred_dpn].filter(x=>x&&x!=="TBD").join(" / ")||"—";
    const qty=it.quantity_check==="CHECK"?`<span class="tag warn">${esc(it.qty_per_assembly)}</span>`:esc(it.qty_per_assembly);
    tr.innerHTML=`<td>${esc(it.item_no)}</td><td>${esc(it.designator)}</td><td>${qty}</td>
      <td>${esc(it.part_category)}</td><td>${esc(it.value)}</td><td>${esc(it.mpn)}</td>
      <td>${esc(it.manufacturer)}</td><td>${esc(dist)}</td><td>${money(it.unit_cost)}</td>
      <td>${esc(it.buy_quantity)}</td><td>${money(it.extended_line_cost)}</td>
      <td>${esc(it.lifecycle_status)}</td>
      <td><span class="tag ${reviewClass(it.review_status)}">${esc(it.review_status||"—")}</span></td>
      <td><button class="linkbtn" data-edit="${it.id}">edit</button>
          <button class="linkbtn bad" data-del="${it.id}">del</button></td>`;
    b.appendChild(tr);
  });
  b.querySelectorAll("[data-edit]").forEach(x=>x.onclick=()=>editItem(Number(x.dataset.edit)));
  b.querySelectorAll("[data-del]").forEach(x=>x.onclick=()=>delItem(Number(x.dataset.del)));
  $("items-empty").style.display=ITEMS.length?"none":"block";
  $("item-count").textContent=ITEMS.length?`(${ITEMS.length})`:"";
}
async function loadProject(slug){
  SLUG=slug;
  if(!slug){$("builder").style.display="none";$("empty").style.display="block";return;}
  const d=await api("GET","/api/project?slug="+encodeURIComponent(slug));
  ITEMS=d.items;
  $("empty").style.display="none";$("builder").style.display="block";
  renderConfigForm($("cfg-form"),d.config,"cfg_");
  renderRollup(d.rollup);renderItems();
  $("dl-master").href="/export/master.csv?slug="+encodeURIComponent(slug);
  $("dl-approved").href="/export/approved_parts.csv?slug="+encodeURIComponent(slug);
  $("dl-json").href="/export/bom.json?slug="+encodeURIComponent(slug);
  location.hash="#/"+slug;
}
const ITEM_KEYS=()=>[...SCHEMA.core_fields,...SCHEMA.advanced_fields].map(f=>f.key);
function editItem(id){
  const it=ITEMS.find(x=>x.id===id);if(!it)return;
  ITEM_KEYS().forEach(k=>{const el=$("if_"+k);if(el)el.value=it[k]==null?"":it[k];});
  $("item-id").value=id;$("item-submit").textContent="Save changes";
  $("item-cancel").style.display="";const t=$("edit-tag");t.textContent="editing #"+it.item_no;t.style.display="";
  $("item-form").scrollIntoView({behavior:"smooth",block:"center"});
}
function resetItem(){
  $("item-form").reset();$("item-id").value="";
  $("item-submit").textContent="Add part";$("item-cancel").style.display="none";$("edit-tag").style.display="none";
}
async function delItem(id){if(!confirm("Delete this line item?"))return;
  try{await api("POST","/api/item/delete",{slug:SLUG,id});await loadProject(SLUG);await loadProjects(SLUG);}
  catch(e){toast(e.message,"bad");}}

// ---- wire up ----
async function boot(){
  SCHEMA=await api("GET","/api/schema");
  renderConfigForm($("new-form"),null,"new_");
  $("new_project_name")&&($("new_currency").value="USD");
  renderFields($("core-fields"),SCHEMA.core_fields,"if_");
  renderFields($("adv-fields"),SCHEMA.advanced_fields,"if_");
  $("lib-chip").textContent="ready";
  await loadProjects();
  $("proj-select").onchange=e=>loadProject(e.target.value);
  const hashSlug=location.hash.startsWith("#/")?decodeURIComponent(location.hash.slice(2)):"";
  if(hashSlug){$("proj-select").value=hashSlug;await loadProject(hashSlug);}else $("empty").style.display="block";

  $("new-toggle").onclick=()=>{const p=$("new-panel");p.style.display=p.style.display==="none"?"block":"none";};
  $("new-create").onclick=async()=>{
    const cfg=collect("new_",configFields().map(c=>c[0]));
    if(!cfg.project_name){toast("project name is required","bad");return;}
    try{const r=await api("POST","/api/projects",{config:cfg});
      $("new-panel").style.display="none";$("new-form").reset();
      await loadProjects(r.slug);$("proj-select").value=r.slug;await loadProject(r.slug);
      toast("project created","ok");}catch(e){toast(e.message,"bad");}
  };
  $("cfg-toggle").onclick=()=>{const p=$("cfg-panel");p.style.display=p.style.display==="none"?"block":"none";};
  $("imp-toggle").onclick=()=>{const p=$("imp-panel");p.style.display=p.style.display==="none"?"block":"none";};
  $("cfg-save").onclick=async()=>{
    try{await api("POST","/api/project/config",{slug:SLUG,config:collect("cfg_",configFields().map(c=>c[0]))});
      await loadProject(SLUG);await loadProjects(SLUG);toast("config saved","ok");}catch(e){toast(e.message,"bad");}
  };
  $("proj-delete").onclick=async()=>{if(!confirm("Delete this whole BOM project?"))return;
    try{await api("POST","/api/project/delete",{slug:SLUG});location.hash="";SLUG=null;
      await loadProjects();$("proj-select").value="";await loadProject("");toast("project deleted","ok");}
    catch(e){toast(e.message,"bad");}};
  $("imp-run").onclick=async()=>{const t=$("imp-csv").value.trim();if(!t){toast("paste a CSV first","bad");return;}
    try{const r=await api("POST","/api/import",{slug:SLUG,csv_text:t});$("imp-csv").value="";
      $("imp-panel").style.display="none";await loadProject(SLUG);await loadProjects(SLUG);toast("imported "+r.added+" line(s)","ok");}
    catch(e){toast(e.message,"bad");}};
  $("item-cancel").onclick=resetItem;
  $("item-form").onsubmit=async e=>{e.preventDefault();
    const body={slug:SLUG,...collect("if_",ITEM_KEYS())};const id=$("item-id").value;if(id)body.id=Number(id);
    try{await api("POST","/api/item",body);resetItem();await loadProject(SLUG);await loadProjects(SLUG);}
    catch(e){toast(e.message,"bad");}};
}
boot().catch(e=>toast("load failed: "+e.message,"bad"));
</script>
</body></html>
"""
