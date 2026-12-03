"""routers/shots — a LAN-only screenshot drop for UI tuning.

Purpose: let the user upload screenshots from phone / iPad / Mac straight into a folder on
the server that Claude can read by path, without an AirDrop→Mac→scp relay. A self-contained
page at `/shots` picks from the device Photos library (plus drag-drop / paste) and POSTs the
raw image bytes to `/api/shots` — no `python-multipart` dependency.

Security: the cockpit is also served publicly (kicad.pondhouse.cloud) with no auth, so every
route here is gated to the LAN. Public traffic arrives through the reverse proxy and always
carries a forwarding header (X-Forwarded-For / CF-Connecting-IP / …); a direct hit to
:8765 on the LAN carries none. We allow only the latter. Uploads land in a gitignored
`.cockpit-shots/` outside any board repo and never in the served static tree.
"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

from ...core import paths

router = APIRouter(tags=["shots"])

_MAX_BYTES = 30 * 1024 * 1024
_FWD_HEADERS = ("x-forwarded-for", "x-forwarded-host", "x-real-ip",
                "cf-connecting-ip", "forwarded")
_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _require_lan(request: Request) -> None:
    """Reject anything that came through the public reverse proxy."""
    if any(h in request.headers for h in _FWD_HEADERS):
        raise HTTPException(403, "screenshots are LAN-only (open http://<lan-ip>:8765/shots)")


def _dir() -> Path:
    d = paths.parts_root() / ".cockpit-shots"
    if not d.exists():
        d.mkdir(parents=True, exist_ok=True)
        (d / ".gitignore").write_text("*\n", encoding="utf-8")     # never committed
    return d


def _ext(data: bytes) -> str:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data[4:12] in (b"ftypheic", b"ftypheix", b"ftypmif1"):
        return ".heic"
    return ".png"


def _safe(name: str) -> str:
    stem = _NAME_RE.sub("-", (name or "shot").rsplit(".", 1)[0]).strip("-") or "shot"
    return stem[:48]


@router.get("/shots", include_in_schema=False)
def shots_page(request: Request):
    _require_lan(request)
    return HTMLResponse(_PAGE)


@router.post("/api/shots")
async def upload(request: Request):
    _require_lan(request)
    data = await request.body()
    if not data:
        raise HTTPException(400, "empty upload")
    if len(data) > _MAX_BYTES:
        raise HTTPException(413, f"too large (>{_MAX_BYTES // (1024 * 1024)} MB)")
    label = _safe(request.query_params.get("device", ""))
    orig = _safe(request.query_params.get("name", "shot"))
    ts = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
    parts = [ts] + ([label] if label and label != "shot" else []) + [orig]
    fname = "-".join(parts) + _ext(data)
    (_dir() / fname).write_bytes(data)
    return {"saved": fname, "bytes": len(data)}


@router.get("/api/shots")
def listing(request: Request):
    _require_lan(request)
    files = sorted(_dir().glob("*"), key=lambda p: p.stat().st_mtime, reverse=True)
    return JSONResponse([
        {"name": p.name, "bytes": p.stat().st_size,
         "at": datetime.fromtimestamp(p.stat().st_mtime).astimezone().isoformat(timespec="seconds")}
        for p in files if p.is_file() and p.name != ".gitignore"
    ])


def _resolve(name: str) -> Path:
    p = (_dir() / name).resolve()
    if p.parent != _dir().resolve() or not p.is_file():   # path-traversal guard
        raise HTTPException(404, "no such shot")
    return p


@router.get("/api/shots/{name}")
def serve(name: str, request: Request):
    _require_lan(request)
    return FileResponse(_resolve(name))


@router.delete("/api/shots/{name}")
def delete(name: str, request: Request):
    _require_lan(request)
    _resolve(name).unlink()
    return {"deleted": name}


_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Cockpit · screenshot drop</title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; }
  body { margin: 0; background: #1b1c1f; color: #d4d7dd;
         font: 15px/1.4 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
  header { padding: 14px 16px; background: #16171a; border-bottom: 1px solid #34363b; }
  h1 { margin: 0; font-size: 16px; } .sub { color: #8a8f98; font-size: 12px; margin-top: 3px; }
  main { padding: 16px; max-width: 900px; margin: 0 auto; }
  .devs { display: flex; gap: 8px; margin-bottom: 12px; flex-wrap: wrap; }
  .dev { padding: 10px 16px; min-height: 44px; border: 1px solid #34363b; border-radius: 8px;
         background: #2d2f34; color: #8a8f98; cursor: pointer; }
  .dev.on { background: #1e2a38; border-color: #7fa8d8; color: #fff; }
  #drop { border: 2px dashed #34363b; border-radius: 12px; padding: 34px 16px; text-align: center;
          background: #232427; cursor: pointer; transition: border-color .15s, background .15s; }
  #drop.hot { border-color: #7fa8d8; background: #1e2a38; }
  #drop b { color: #d4d7dd; } #drop span { color: #8a8f98; font-size: 13px; }
  input[type=file] { display: none; }
  #msg { min-height: 20px; margin: 10px 2px; font-size: 13px; color: #5fd38d; }
  .grid { display: grid; gap: 10px; grid-template-columns: repeat(auto-fill, minmax(140px, 1fr)); }
  .card { border: 1px solid #34363b; border-radius: 10px; overflow: hidden; background: #232427; }
  .card img { width: 100%; height: 110px; object-fit: cover; background: #0d0f12; display: block; }
  .meta { padding: 6px 8px; font-size: 11px; color: #8a8f98; display: flex; justify-content: space-between; gap: 6px; }
  .meta button { background: none; border: 0; color: #8a8f98; cursor: pointer; font-size: 13px; padding: 0 2px; }
  .meta button:hover { color: #ff7b7b; }
  .name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
</style></head>
<body>
<header><h1>📸 Screenshot drop</h1>
  <div class="sub">Uploads land on the server for Claude to review. LAN only.</div></header>
<main>
  <div class="devs" id="devs">
    <div class="dev" data-d="phone">Phone</div>
    <div class="dev" data-d="ipad">iPad</div>
    <div class="dev" data-d="mac">Mac</div>
  </div>
  <label id="drop" for="file">
    <div><b>Tap to choose a screenshot</b> &nbsp;·&nbsp; <span>or drag / paste here</span></div>
    <div><span>iOS/iPadOS/Mac will open your Photos library</span></div>
  </label>
  <input id="file" type="file" accept="image/*" multiple>
  <div id="msg"></div>
  <div class="grid" id="grid"></div>
</main>
<script>
const $ = s => document.querySelector(s);
let device = /iphone/i.test(navigator.userAgent) ? 'phone'
           : /ipad/i.test(navigator.userAgent) ? 'ipad'
           : /macintosh/i.test(navigator.userAgent) ? 'mac' : '';
function paintDevs() { document.querySelectorAll('.dev').forEach(e => e.classList.toggle('on', e.dataset.d === device)); }
$('#devs').addEventListener('click', e => { const d = e.target.closest('.dev'); if (d) { device = d.dataset.d; paintDevs(); } });
paintDevs();

const drop = $('#drop');
['dragenter','dragover'].forEach(t => drop.addEventListener(t, e => { e.preventDefault(); drop.classList.add('hot'); }));
['dragleave','drop'].forEach(t => drop.addEventListener(t, e => { e.preventDefault(); drop.classList.remove('hot'); }));
drop.addEventListener('drop', e => send([...e.dataTransfer.files]));
$('#file').addEventListener('change', e => send([...e.target.files]));
window.addEventListener('paste', e => { const f = [...e.clipboardData.files]; if (f.length) send(f); });

async function send(files) {
  files = files.filter(f => f.type.startsWith('image/'));
  if (!files.length) return;
  $('#msg').textContent = 'Uploading ' + files.length + '…';
  let ok = 0;
  for (const f of files) {
    try {
      const q = new URLSearchParams({ name: f.name, device });
      const r = await fetch('/api/shots?' + q, { method: 'POST', headers: { 'Content-Type': f.type }, body: f });
      if (r.ok) ok++;
    } catch (_) {}
  }
  $('#msg').textContent = '✓ uploaded ' + ok + ' of ' + files.length + ' — tell Claude to look at the latest';
  load();
}

async function load() {
  const r = await fetch('/api/shots'); const items = await r.json();
  $('#grid').innerHTML = items.map(it => `
    <div class="card">
      <a href="/api/shots/${encodeURIComponent(it.name)}" target="_blank"><img src="/api/shots/${encodeURIComponent(it.name)}"></a>
      <div class="meta"><span class="name" title="${it.name}">${it.name}</span>
        <button data-del="${encodeURIComponent(it.name)}">✕</button></div>
    </div>`).join('');
}
$('#grid').addEventListener('click', async e => {
  const b = e.target.closest('[data-del]'); if (!b) return;
  await fetch('/api/shots/' + b.dataset.del, { method: 'DELETE' }); load();
});
load();
</script>
</body></html>"""
