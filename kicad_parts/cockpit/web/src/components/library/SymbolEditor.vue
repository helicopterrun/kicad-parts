<script setup>
// Graphical symbol editor — rehosted near-verbatim from kp-web. The proven geometry /
// hit-testing / pointer / inspector logic is unchanged; only the API URLs (→ /api/lib/*),
// the toast/status helpers and the keyboard guard are adapted, and the board glue dropped.
// It manipulates the symbol model imperatively and addresses elements by their global IDs
// (unique in the SPA), so document.getElementById works exactly as before.
import { onMounted, onUnmounted } from 'vue'

const $ = (id) => document.getElementById(id)
const esc = (s) => (s == null ? '' : String(s)).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]))
const enc = encodeURIComponent
async function jget(u) { const r = await fetch(u); if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.status); return r.json() }
async function jpost(u, b) { const r = await fetch(u, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b) }); const j = await r.json().catch(() => ({})); if (!r.ok) throw new Error(j.detail || r.status); return j }
function setStatus(t) { const e = $('edStatus'); if (e) e.textContent = t || '' }
function toast(m, k) { const host = $('edToasts'); if (!host) return; const d = document.createElement('div'); d.className = 'edtoast ' + (k || 'ok'); d.textContent = m; host.appendChild(d); setTimeout(() => d.remove(), 3400) }

const ETYPES = ['passive', 'input', 'output', 'bidirectional', 'power_in', 'power_out', 'tri_state', 'open_collector', 'open_emitter', 'no_connect', 'unspecified', 'free']
const GRIDMM = 1.27
const PINSTYLES = ['line', 'inverted', 'clock', 'inverted_clock', 'input_low', 'clock_low', 'output_low', 'edge_clock_high', 'non_logic']
const FILLS = ['none', 'outline', 'background']
let ED = { model: null, libId: null, unit: 0, sel: null, tool: 'select', view: { s: 8, ox: 0, oy: 0 }, hist: [], hpos: -1, dirty: false }
const EC = { grid: '#23262c', axis: '#3a414e', pin: '#ff7a6b', gfx: '#62b6ff', gfxbg: '#62b6ff26', gfxout: '#62b6ff55', ptext: '#5fd38a', gtext: '#62b6ff', lbl: '#dfe4ea', num: '#ffb454', sel: '#ffd23f', handle: '#ffd23f' }
const snap = (v) => Math.round(v / GRIDMM) * GRIDMM
const r4 = (v) => Math.round(v * 1e4) / 1e4
const toPx = (x, y) => [ED.view.ox + x * ED.view.s, ED.view.oy - y * ED.view.s]
const toMM = (px, py) => [(px - ED.view.ox) / ED.view.s, (ED.view.oy - py) / ED.view.s]
const HTmm = () => 10 / ED.view.s
function selEl() {
  if (!ED.sel || !ED.model) return null; const u = ED.model.units[ED.unit]
  if (ED.sel.type === 'pin') return u && u.pins[ED.sel.idx]
  if (ED.sel.type === 'gfx') return u && u.graphics[ED.sel.idx]
  if (ED.sel.type === 'prop') return ED.model.properties[ED.sel.idx]
}

let edTimer
async function edSearch() {
  const q = $('edQ').value.trim()
  if (!q) { $('edResults').innerHTML = '<div class="muted" style="padding:8px">Type to search.</div>'; return }
  const { results } = await jget('/api/lib/search?q=' + enc(q))
  $('edResults').innerHTML = results.map((r) => { const t = r.source === 'house' ? '<span class="tag house">House</span>' : '<span class="tag">stock→clone</span>'; return '<div class="hit" data-id="' + esc(r.lib_id) + '"><span class="id">' + esc(r.lib_id) + '</span>' + t + '<span class="d">' + esc(r.description) + '</span></div>' }).join('') || '<div class="muted" style="padding:8px">no matches</div>'
  $('edResults').querySelectorAll('.hit').forEach((el) => { el.onclick = () => openEditor(el.dataset.id) })
}
async function openEditor(libId, keep) {
  let m; try { m = await jget('/api/lib/symbol/model?lib_id=' + enc(libId)) } catch (e) { return toast(e.message, 'bad') }
  if (!m.editable) {
    if (libId.startsWith('House:')) return toast(m.note || 'read-only symbol', 'warn')
    const nm = (prompt('Clone ' + libId + ' into House as:', libId.split(':').pop()) || '').trim(); if (!nm) return
    let r; try { r = await jpost('/api/lib/symbol/clone', { lib_id: libId, name: nm }) } catch (e) { return toast(e.message, 'bad') }
    toast('cloned → ' + r.lib_id, 'ok'); return openEditor(r.lib_id)
  }
  ED.model = m; ED.libId = m.lib_id; ED.unit = 0; ED.sel = null; ED.hist = []; ED.hpos = -1; ED.dirty = false; pushHistory()
  $('edPick').style.display = 'none'; $('edWorkspace').style.display = 'block'
  if (!keep) edFit(); edRender()
}
function snapshot() { return JSON.stringify({ name: ED.model.name, properties: ED.model.properties, units: ED.model.units }) }
function pushHistory() { ED.hist = ED.hist.slice(0, ED.hpos + 1); ED.hist.push(snapshot()); if (ED.hist.length > 80) ED.hist.shift(); ED.hpos = ED.hist.length - 1 }
function restore(s) { const o = JSON.parse(s); ED.model.name = o.name; ED.model.properties = o.properties; ED.model.units = o.units; if (ED.unit >= ED.model.units.length) ED.unit = 0; ED.sel = null }
function act(fn) { pushHistory(); fn(); ED.dirty = true; edRender() }

function pinSeg(p) { const r = p.rot * Math.PI / 180; return [[p.x, p.y], [p.x + p.length * Math.cos(r), p.y + p.length * Math.sin(r)]] }
function d2(a, b) { return Math.hypot(a[0] - b[0], a[1] - b[1]) }
function distSeg(p, a, b) { const vx = b[0] - a[0], vy = b[1] - a[1]; const L = vx * vx + vy * vy; if (L < 1e-9) return d2(p, a); let t = ((p[0] - a[0]) * vx + (p[1] - a[1]) * vy) / L; t = Math.max(0, Math.min(1, t)); return d2(p, [a[0] + t * vx, a[1] + t * vy]) }
function circ3(a, b, c) { const d = 2 * (a[0] * (b[1] - c[1]) + b[0] * (c[1] - a[1]) + c[0] * (a[1] - b[1])); if (Math.abs(d) < 1e-9) return null; const a2 = a[0] * a[0] + a[1] * a[1], b2 = b[0] * b[0] + b[1] * b[1], c2 = c[0] * c[0] + c[1] * c[1]; const ux = (a2 * (b[1] - c[1]) + b2 * (c[1] - a[1]) + c2 * (a[1] - b[1])) / d, uy = (a2 * (c[0] - b[0]) + b2 * (a[0] - c[0]) + c2 * (b[0] - a[0])) / d; return { c: [ux, uy], r: Math.hypot(a[0] - ux, a[1] - uy) } }
function arcPts(s, m, e) { const o = circ3(s, m, e); if (!o) return [s, m, e]; const a0 = Math.atan2(s[1] - o.c[1], s[0] - o.c[0]); let a1 = Math.atan2(e[1] - o.c[1], e[0] - o.c[0]), am = Math.atan2(m[1] - o.c[1], m[0] - o.c[0]); const TAU = 2 * Math.PI; const nm = (a) => { while (a < a0) a += TAU; while (a >= a0 + TAU) a -= TAU; return a }; let amn = nm(am), a1n = nm(a1); const end = amn <= a1n ? a1n : a1n - TAU, out = []; for (let i = 0; i <= 24; i++) { const a = a0 + (end - a0) * i / 24; out.push([o.c[0] + o.r * Math.cos(a), o.c[1] + o.r * Math.sin(a)]) } return out }
function gfxBounds(g) { const pts = []; if (g.kind === 'rectangle') { pts.push(g.start, g.end) } else if (g.kind === 'circle') { pts.push([g.center[0] - g.radius, g.center[1] - g.radius], [g.center[0] + g.radius, g.center[1] + g.radius]) } else if (g.kind === 'polyline') { g.pts.forEach((p) => pts.push(p)) } else if (g.kind === 'arc') { arcPts(g.start, g.mid, g.end).forEach((p) => pts.push(p)) } else if (g.kind === 'text') { pts.push([g.x, g.y]) } return pts }
function hitGfx(g, mm) {
  const HT = HTmm()
  if (g.kind === 'rectangle') { const x1 = Math.min(g.start[0], g.end[0]), x2 = Math.max(g.start[0], g.end[0]), y1 = Math.min(g.start[1], g.end[1]), y2 = Math.max(g.start[1], g.end[1]); if (mm[0] >= x1 - HT && mm[0] <= x2 + HT && mm[1] >= y1 - HT && mm[1] <= y2 + HT) return Math.abs(mm[0] - x1) < HT || Math.abs(mm[0] - x2) < HT || Math.abs(mm[1] - y1) < HT || Math.abs(mm[1] - y2) < HT || (g.fill && g.fill !== 'none') }
  else if (g.kind === 'circle') { const d = d2(mm, g.center); return Math.abs(d - g.radius) < HT || (g.fill && g.fill !== 'none' && d < g.radius) }
  else if (g.kind === 'polyline') { for (let i = 0; i + 1 < g.pts.length; i++) if (distSeg(mm, g.pts[i], g.pts[i + 1]) < HT) return true }
  else if (g.kind === 'arc') { const a = arcPts(g.start, g.mid, g.end); for (let i = 0; i + 1 < a.length; i++) if (distSeg(mm, a[i], a[i + 1]) < HT) return true }
  else if (g.kind === 'text') { return d2(mm, [g.x, g.y]) < HT * 1.6 } return false
}
function allPts() { const out = []; if (!ED.model) return out; const u = ED.model.units[ED.unit]; if (u) { u.pins.forEach((p) => { const [a, b] = pinSeg(p); out.push(a, b) }); u.graphics.forEach((g) => gfxBounds(g).forEach((p) => out.push(p))) } ED.model.properties.forEach((p) => { if (!p.hide) out.push([p.x, p.y]) }); return out }
function edFit() { const w = $('ecanvasWrap'); const W = w.clientWidth || 600, H = w.clientHeight || 400; const pts = allPts(); let x1 = -6.35, y1 = -6.35, x2 = 6.35, y2 = 6.35; if (pts.length) { x1 = Math.min(...pts.map((p) => p[0])); x2 = Math.max(...pts.map((p) => p[0])); y1 = Math.min(...pts.map((p) => p[1])); y2 = Math.max(...pts.map((p) => p[1])) } const sx = (x2 - x1) || 10, sy = (y2 - y1) || 10; ED.view.s = Math.max(2, Math.min(W / sx, H / sy) * 0.82); const cx = (x1 + x2) / 2, cy = (y1 + y2) / 2; ED.view.ox = W / 2 - cx * ED.view.s; ED.view.oy = H / 2 + cy * ED.view.s }

function edRender() {
  if (!ED.model) return
  $('edName').textContent = ED.model.name + (ED.dirty ? ' •' : '')
  const us = ED.model.units; $('edUnit').innerHTML = us.map((u, i) => '<option value="' + i + '"' + (i === ED.unit ? ' selected' : '') + '>' + esc(u.name) + ' (' + u.pins.length + 'p/' + u.graphics.length + 'g)</option>').join('')
  $('edUndo').disabled = ED.hpos <= 0; $('edRedo').disabled = ED.hpos >= ED.hist.length - 1
  $('edDel').disabled = $('edDup').disabled = !ED.sel
  edRenderCanvas(); edInspect()
}
function edRenderCanvas() {
  const wrap = $('ecanvasWrap'), svg = $('ecanvas'); const W = wrap.clientWidth || 600, H = wrap.clientHeight || 400
  svg.setAttribute('viewBox', '0 0 ' + W + ' ' + H); svg.setAttribute('width', W); svg.setAttribute('height', H)
  let out = ''
  const px = GRIDMM * ED.view.s
  if (px >= 7) { const [mnx, mxy] = toMM(0, 0), [mxx, mny] = toMM(W, H); let n = 0; for (let gx = Math.floor(mnx / GRIDMM) * GRIDMM; gx <= mxx && n < 500; gx += GRIDMM, n++) { const [sx] = toPx(gx, 0); out += '<line x1="' + sx + '" y1="0" x2="' + sx + '" y2="' + H + '" stroke="' + EC.grid + '" stroke-width="1"/>' } for (let gy = Math.floor(mny / GRIDMM) * GRIDMM; gy <= mxy && n < 1000; gy += GRIDMM, n++) { const [, sy] = toPx(0, gy); out += '<line x1="0" y1="' + sy + '" x2="' + W + '" y2="' + sy + '" stroke="' + EC.grid + '" stroke-width="1"/>' } }
  const [ax, ay] = toPx(0, 0); out += '<line x1="' + ax + '" y1="0" x2="' + ax + '" y2="' + H + '" stroke="' + EC.axis + '" stroke-width="1.5"/><line x1="0" y1="' + ay + '" x2="' + W + '" y2="' + ay + '" stroke="' + EC.axis + '" stroke-width="1.5"/>'
  const u = ED.model.units[ED.unit]
  ED.model.properties.forEach((p, i) => { if (p.hide) return; const [x, y] = toPx(p.x, p.y); const sel = ED.sel && ED.sel.type === 'prop' && ED.sel.idx === i; out += '<text x="' + x + '" y="' + y + '" fill="' + (sel ? EC.sel : EC.ptext) + '" font-size="' + Math.max(9, p.size * ED.view.s) + '" text-anchor="middle" dominant-baseline="middle">' + esc((p.key === 'Reference' || p.key === 'Value') ? p.value : p.key) + '</text>' })
  if (u) u.graphics.forEach((g, i) => {
    const sel = ED.sel && ED.sel.type === 'gfx' && ED.sel.idx === i; const sc = sel ? EC.sel : EC.gfx, sw = sel ? 8 : 6; const fc = g.fill === 'background' ? EC.gfxbg : (g.fill === 'outline' ? EC.gfxout : 'none')
    if (g.kind === 'rectangle') { const [x1, y1] = toPx(g.start[0], g.start[1]), [x2, y2] = toPx(g.end[0], g.end[1]); out += '<rect x="' + Math.min(x1, x2) + '" y="' + Math.min(y1, y2) + '" width="' + Math.abs(x2 - x1) + '" height="' + Math.abs(y2 - y1) + '" fill="' + fc + '" stroke="' + sc + '" stroke-width="' + sw + '"/>' }
    else if (g.kind === 'circle') { const [cx, cy] = toPx(g.center[0], g.center[1]); out += '<circle cx="' + cx + '" cy="' + cy + '" r="' + (g.radius * ED.view.s) + '" fill="' + fc + '" stroke="' + sc + '" stroke-width="' + sw + '"/>' }
    else if (g.kind === 'polyline') { out += '<polyline points="' + g.pts.map((p) => toPx(p[0], p[1]).join(',')).join(' ') + '" fill="' + fc + '" stroke="' + sc + '" stroke-width="' + sw + '"/>' }
    else if (g.kind === 'arc') { out += '<polyline points="' + arcPts(g.start, g.mid, g.end).map((p) => toPx(p[0], p[1]).join(',')).join(' ') + '" fill="none" stroke="' + sc + '" stroke-width="' + sw + '"/>' }
    else if (g.kind === 'text') { const [x, y] = toPx(g.x, g.y); out += '<text x="' + x + '" y="' + y + '" fill="' + (sel ? EC.sel : EC.gtext) + '" font-size="' + Math.max(9, (g.text_size || 1.27) * ED.view.s) + '" text-anchor="middle" dominant-baseline="middle">' + esc(g.text || '') + '</text>' }
  })
  if (u) u.pins.forEach((p, i) => {
    const sel = ED.sel && ED.sel.type === 'pin' && ED.sel.idx === i; const [a, b] = pinSeg(p); const [ex, ey] = toPx(a[0], a[1]), [bx, by] = toPx(b[0], b[1])
    out += '<line x1="' + ex + '" y1="' + ey + '" x2="' + bx + '" y2="' + by + '" stroke="' + (sel ? EC.sel : EC.pin) + '" stroke-width="' + (sel ? 8 : 6) + '" stroke-linecap="round"/><circle cx="' + ex + '" cy="' + ey + '" r="4" fill="' + (sel ? EC.sel : EC.pin) + '"/>'
    out += '<text x="' + ((ex + bx) / 2) + '" y="' + ((ey + by) / 2 - 4) + '" fill="' + EC.num + '" font-size="11" text-anchor="middle">' + esc(p.number) + '</text>'
    out += '<text x="' + bx + '" y="' + by + '" fill="' + EC.lbl + '" font-size="11" text-anchor="middle" dominant-baseline="middle">' + esc(p.name === '~' ? '' : p.name) + '</text>'
  })
  handles().forEach((h) => { const [x, y] = toPx(h.x, h.y); out += '<rect x="' + (x - 5) + '" y="' + (y - 5) + '" width="10" height="10" fill="#fff" stroke="' + EC.handle + '" stroke-width="3"/>' })
  svg.innerHTML = out
}
function handles() {
  const el = selEl(); if (!el) return []; const t = ED.sel.type
  if (t === 'pin') return [{ x: el.x, y: el.y, role: 'pos' }]
  if (t === 'prop') return [{ x: el.x, y: el.y, role: 'pos' }]
  if (t === 'gfx') { if (el.kind === 'rectangle') return [{ x: el.start[0], y: el.start[1], role: 'start' }, { x: el.end[0], y: el.end[1], role: 'end' }, { x: el.start[0], y: el.end[1], role: 'sw' }, { x: el.end[0], y: el.start[1], role: 'ne' }]; if (el.kind === 'circle') return [{ x: el.center[0], y: el.center[1], role: 'center' }, { x: el.center[0] + el.radius, y: el.center[1], role: 'radius' }]; if (el.kind === 'arc') return [{ x: el.start[0], y: el.start[1], role: 'start' }, { x: el.mid[0], y: el.mid[1], role: 'mid' }, { x: el.end[0], y: el.end[1], role: 'end' }]; if (el.kind === 'polyline') return el.pts.map((p, i) => ({ x: p[0], y: p[1], role: 'v' + i })); if (el.kind === 'text') return [{ x: el.x, y: el.y, role: 'pos' }] } return []
}

function nextNum() { let mx = 0; ED.model.units.forEach((uu) => uu.pins.forEach((p) => { const n = parseInt(p.number); if (!isNaN(n)) mx = Math.max(mx, n) })); return String(mx + 1) }
function shiftGfx(g, dx, dy) { if (g.kind === 'rectangle') { g.start = [r4(g.start[0] + dx), r4(g.start[1] + dy)]; g.end = [r4(g.end[0] + dx), r4(g.end[1] + dy)] } else if (g.kind === 'circle') g.center = [r4(g.center[0] + dx), r4(g.center[1] + dy)]; else if (g.kind === 'polyline') g.pts = g.pts.map((p) => [r4(p[0] + dx), r4(p[1] + dy)]); else if (g.kind === 'arc') { g.start = [r4(g.start[0] + dx), r4(g.start[1] + dy)]; g.mid = [r4(g.mid[0] + dx), r4(g.mid[1] + dy)]; g.end = [r4(g.end[0] + dx), r4(g.end[1] + dy)] } else if (g.kind === 'text') { g.x = r4(g.x + dx); g.y = r4(g.y + dy) } }
function addAt(mm) {
  const x = snap(mm[0]), y = snap(mm[1]), u = ED.model.units[ED.unit]; const t = ED.tool; pushHistory()
  if (t === 'pin') { u.pins.push({ kind: 'pin', etype: 'passive', style: 'line', x, y, rot: 0, length: 2.54, name: '~', number: nextNum(), hide: false }); ED.sel = { type: 'pin', idx: u.pins.length - 1 } }
  else if (t === 'rectangle') { u.graphics.push({ kind: 'rectangle', start: [x, y], end: [r4(x + 5.08), r4(y - 5.08)], stroke_width: 0.254, fill: 'none' }); ED.sel = { type: 'gfx', idx: u.graphics.length - 1 } }
  else if (t === 'circle') { u.graphics.push({ kind: 'circle', center: [x, y], radius: 2.54, stroke_width: 0.254, fill: 'none' }); ED.sel = { type: 'gfx', idx: u.graphics.length - 1 } }
  else if (t === 'polyline') { u.graphics.push({ kind: 'polyline', pts: [[x, y], [r4(x + 2.54), y], [r4(x + 2.54), r4(y - 2.54)]], stroke_width: 0.254, fill: 'none' }); ED.sel = { type: 'gfx', idx: u.graphics.length - 1 } }
  else if (t === 'arc') { u.graphics.push({ kind: 'arc', start: [r4(x - 2.54), y], mid: [x, r4(y + 2.54)], end: [r4(x + 2.54), y], stroke_width: 0.254, fill: 'none' }); ED.sel = { type: 'gfx', idx: u.graphics.length - 1 } }
  else if (t === 'text') { u.graphics.push({ kind: 'text', text: 'TEXT', x, y, rot: 0, text_size: 1.27, text_italic: false }); ED.sel = { type: 'gfx', idx: u.graphics.length - 1 } }
  ED.dirty = true; ED.tool = 'select'; $('edTools').querySelectorAll('[data-tool]').forEach((x2) => x2.classList.toggle('on', x2.dataset.tool === 'select')); edRender()
}
function applyMove(orig, dx, dy) { const el = selEl(); if (!el) return; const sx = snap(dx), sy = snap(dy); if (ED.sel.type === 'pin' || ED.sel.type === 'prop') { el.x = r4(orig.x + sx); el.y = r4(orig.y + sy) } else { const g = el; if (g.kind === 'rectangle') { g.start = [r4(orig.start[0] + sx), r4(orig.start[1] + sy)]; g.end = [r4(orig.end[0] + sx), r4(orig.end[1] + sy)] } else if (g.kind === 'circle') g.center = [r4(orig.center[0] + sx), r4(orig.center[1] + sy)]; else if (g.kind === 'polyline') g.pts = orig.pts.map((p) => [r4(p[0] + sx), r4(p[1] + sy)]); else if (g.kind === 'arc') { g.start = [r4(orig.start[0] + sx), r4(orig.start[1] + sy)]; g.mid = [r4(orig.mid[0] + sx), r4(orig.mid[1] + sy)]; g.end = [r4(orig.end[0] + sx), r4(orig.end[1] + sy)] } else if (g.kind === 'text') { g.x = r4(orig.x + sx); g.y = r4(orig.y + sy) } } }
function applyHandle(role, orig, mm) { const el = selEl(); if (!el) return; const x = snap(mm[0]), y = snap(mm[1]); if (ED.sel.type === 'pin' || ED.sel.type === 'prop' || el.kind === 'text') { el.x = x; el.y = y; return } const g = el; if (g.kind === 'rectangle') { if (role === 'start') g.start = [x, y]; else if (role === 'end') g.end = [x, y]; else if (role === 'sw') { g.start[0] = x; g.end[1] = y } else if (role === 'ne') { g.end[0] = x; g.start[1] = y } } else if (g.kind === 'circle') { if (role === 'center') g.center = [x, y]; else g.radius = r4(Math.max(GRIDMM, d2(g.center, [x, y]))) } else if (g.kind === 'arc') { g[role] = [x, y] } else if (g.kind === 'polyline') { const i = +role.slice(1); g.pts[i] = [x, y] } }

function inum(id, v, step) { return '<input id="' + id + '" data-ed type="number" step="' + (step || GRIDMM) + '" value="' + v + '">' }
function isel(id, v, opts) { return '<select id="' + id + '" data-ed>' + opts.map((o) => '<option' + (o === v ? ' selected' : '') + '>' + o + '</option>').join('') + '</select>' }
function strokeFill(el) { return '<div class="ed-g2"><div class="ed-f"><label>stroke mm</label>' + inum('if_sw', el.stroke_width != null ? el.stroke_width : 0.254, 0.01) + '</div><div class="ed-f"><label>fill</label>' + isel('if_fill', el.fill || 'none', FILLS) + '</div></div>' }
function edInspect() {
  const host = $('einspect'), el = selEl()
  if (!el) { host.innerHTML = '<div class="muted x">Nothing selected. Tap an element on the canvas, pick a tool to add one, or use the Symbol panel below.</div><div id="edSymPanel"></div>'; edSymPanel(); return }
  let h = ''; const t = ED.sel.type
  if (t === 'pin') { h = '<div class="ed-h">Pin</div><div class="ed-g2"><div class="ed-f"><label>number</label><input id="if_num" data-ed value="' + esc(el.number) + '"></div><div class="ed-f"><label>name</label><input id="if_name" data-ed value="' + esc(el.name) + '"></div></div>' + '<div class="ed-g2"><div class="ed-f"><label>electrical</label>' + isel('if_et', el.etype, ETYPES) + '</div><div class="ed-f"><label>style</label>' + isel('if_st', el.style || 'line', PINSTYLES) + '</div></div>' + '<div class="ed-g3"><div class="ed-f"><label>x</label>' + inum('if_x', el.x) + '</div><div class="ed-f"><label>y</label>' + inum('if_y', el.y) + '</div><div class="ed-f"><label>rot</label>' + isel('if_rot', String(el.rot), ['0', '90', '180', '270']) + '</div></div>' + '<div class="ed-g2"><div class="ed-f"><label>length mm</label>' + inum('if_len', el.length, 0.01) + '</div><div class="ed-f"><label class="ed-chk"><input id="if_hide" data-ed type="checkbox"' + (el.hide ? ' checked' : '') + '> hidden</label></div></div>' }
  else if (t === 'prop') { h = '<div class="ed-h">Property</div><div class="ed-f"><label>key</label><input id="if_key" data-ed value="' + esc(el.key) + '"' + ((el.key === 'Reference' || el.key === 'Value') ? ' readonly' : '') + '></div>' + '<div class="ed-f"><label>value</label><input id="if_val" data-ed value="' + esc(el.value) + '"></div>' + '<div class="ed-g3"><div class="ed-f"><label>x</label>' + inum('if_x', el.x) + '</div><div class="ed-f"><label>y</label>' + inum('if_y', el.y) + '</div><div class="ed-f"><label>size</label>' + inum('if_size', el.size, 0.001) + '</div></div>' + '<div class="ed-g2"><label class="ed-chk"><input id="if_it" data-ed type="checkbox"' + (el.italic ? ' checked' : '') + '> italic</label><label class="ed-chk"><input id="if_hide" data-ed type="checkbox"' + (el.hide ? ' checked' : '') + '> hidden</label></div>' }
  else if (el.kind === 'rectangle') { h = '<div class="ed-h">Rectangle</div><div class="ed-g2"><div class="ed-f"><label>x1</label>' + inum('if_x1', el.start[0]) + '</div><div class="ed-f"><label>y1</label>' + inum('if_y1', el.start[1]) + '</div><div class="ed-f"><label>x2</label>' + inum('if_x2', el.end[0]) + '</div><div class="ed-f"><label>y2</label>' + inum('if_y2', el.end[1]) + '</div></div>' + strokeFill(el) }
  else if (el.kind === 'circle') { h = '<div class="ed-h">Circle</div><div class="ed-g3"><div class="ed-f"><label>cx</label>' + inum('if_cx', el.center[0]) + '</div><div class="ed-f"><label>cy</label>' + inum('if_cy', el.center[1]) + '</div><div class="ed-f"><label>r</label>' + inum('if_r', el.radius, 0.01) + '</div></div>' + strokeFill(el) }
  else if (el.kind === 'arc') { h = '<div class="ed-h">Arc</div><div class="ed-g2"><div class="ed-f"><label>start x</label>' + inum('if_sx', el.start[0]) + '</div><div class="ed-f"><label>start y</label>' + inum('if_sy', el.start[1]) + '</div><div class="ed-f"><label>mid x</label>' + inum('if_mx', el.mid[0]) + '</div><div class="ed-f"><label>mid y</label>' + inum('if_my', el.mid[1]) + '</div><div class="ed-f"><label>end x</label>' + inum('if_ex', el.end[0]) + '</div><div class="ed-f"><label>end y</label>' + inum('if_ey', el.end[1]) + '</div></div>' + strokeFill(el) }
  else if (el.kind === 'polyline') { h = '<div class="ed-h">Polyline <span class="sp"></span><button class="x" id="if_addv">＋ pt</button></div>' + el.pts.map((p, i) => '<div class="ed-g3 plrow"><div class="ed-f"><label>x' + i + '</label><input class="plx" data-ed type="number" step="' + GRIDMM + '" value="' + p[0] + '"></div><div class="ed-f"><label>y' + i + '</label><input class="ply" data-ed type="number" step="' + GRIDMM + '" value="' + p[1] + '"></div><div class="ed-f"><label>&nbsp;</label><button class="x pldel" data-i="' + i + '">✕</button></div></div>').join('') + strokeFill(el) }
  else if (el.kind === 'text') { h = '<div class="ed-h">Text</div><div class="ed-f"><label>text</label><input id="if_txt" data-ed value="' + esc(el.text || '') + '"></div><div class="ed-g3"><div class="ed-f"><label>x</label>' + inum('if_x', el.x) + '</div><div class="ed-f"><label>y</label>' + inum('if_y', el.y) + '</div><div class="ed-f"><label>size</label>' + inum('if_size', el.text_size || 1.27, 0.001) + '</div></div><label class="ed-chk"><input id="if_it" data-ed type="checkbox"' + (el.text_italic ? ' checked' : '') + '> italic</label>' }
  host.innerHTML = h + '<div id="edSymPanel"></div>'
  host.querySelectorAll('[data-ed]').forEach((inp) => { inp.onchange = () => { pushHistory(); applyInspect(); ED.dirty = true; edRender() } })
  if ($('if_addv')) $('if_addv').onclick = () => act(() => { const e = selEl(); const last = e.pts[e.pts.length - 1]; e.pts.push([r4(last[0] + GRIDMM), last[1]]) })
  host.querySelectorAll('.pldel').forEach((b) => { b.onclick = () => act(() => { const e = selEl(); if (e.pts.length > 2) e.pts.splice(+b.dataset.i, 1) }) })
  edSymPanel()
}
function gnum(id) { const e = $(id); return e ? r4(parseFloat(e.value) || 0) : 0 }
function gval(id) { const e = $(id); return e ? e.value : '' }
function gchk(id) { const e = $(id); return e ? e.checked : false }
function applyInspect() {
  const el = selEl(); if (!el) return; const t = ED.sel.type
  if (t === 'pin') { el.number = gval('if_num'); el.name = gval('if_name') || '~'; el.etype = gval('if_et'); el.style = gval('if_st'); el.x = snap(gnum('if_x')); el.y = snap(gnum('if_y')); el.rot = parseFloat(gval('if_rot')) || 0; el.length = gnum('if_len'); el.hide = gchk('if_hide') }
  else if (t === 'prop') { if (el.key !== 'Reference' && el.key !== 'Value') el.key = gval('if_key') || el.key; el.value = gval('if_val'); el.x = snap(gnum('if_x')); el.y = snap(gnum('if_y')); el.size = gnum('if_size'); el.italic = gchk('if_it'); el.hide = gchk('if_hide') }
  else if (el.kind === 'rectangle') { el.start = [snap(gnum('if_x1')), snap(gnum('if_y1'))]; el.end = [snap(gnum('if_x2')), snap(gnum('if_y2'))]; el.stroke_width = gnum('if_sw'); el.fill = gval('if_fill') }
  else if (el.kind === 'circle') { el.center = [snap(gnum('if_cx')), snap(gnum('if_cy'))]; el.radius = gnum('if_r'); el.stroke_width = gnum('if_sw'); el.fill = gval('if_fill') }
  else if (el.kind === 'arc') { el.start = [snap(gnum('if_sx')), snap(gnum('if_sy'))]; el.mid = [snap(gnum('if_mx')), snap(gnum('if_my'))]; el.end = [snap(gnum('if_ex')), snap(gnum('if_ey'))]; el.stroke_width = gnum('if_sw'); el.fill = gval('if_fill') }
  else if (el.kind === 'polyline') { const xs = $('einspect').querySelectorAll('.plx'), ys = $('einspect').querySelectorAll('.ply'); el.pts = [...xs].map((x, i) => [snap(parseFloat(x.value) || 0), snap(parseFloat(ys[i].value) || 0)]); el.stroke_width = gnum('if_sw'); el.fill = gval('if_fill') }
  else if (el.kind === 'text') { el.text = gval('if_txt'); el.x = snap(gnum('if_x')); el.y = snap(gnum('if_y')); el.text_size = gnum('if_size'); el.text_italic = gchk('if_it') }
}
function edSymPanel() {
  const host = $('edSymPanel'); if (!host) return
  let h = '<div class="ed-h">Symbol properties <span class="sp"></span><button class="x" id="edAddProp">＋</button></div>'
  h += ED.model.properties.map((p, i) => '<div class="prow"><span class="pk" title="' + esc(p.key) + '">' + esc(p.key) + '</span><input data-pi="' + i + '" class="pval" value="' + esc(p.value) + '" placeholder="(value)"><label class="ed-chk"><input type="checkbox" class="phide" data-pi="' + i + '"' + (p.hide ? ' checked' : '') + '>hide</label><button class="x psel" data-pi="' + i + '">✎</button></div>').join('')
  host.innerHTML = h
  $('edAddProp').onclick = () => act(() => { const k = (prompt('Property key:', 'MPN') || '').trim(); if (!k) return; ED.model.properties.push({ key: k, value: '', x: 0, y: 0, rot: 0, size: 1.016, italic: true, hide: true }) })
  host.querySelectorAll('.pval').forEach((inp) => { inp.onchange = () => { pushHistory(); ED.model.properties[+inp.dataset.pi].value = inp.value; ED.dirty = true; edRenderCanvas() } })
  host.querySelectorAll('.phide').forEach((c) => { c.onchange = () => { pushHistory(); ED.model.properties[+c.dataset.pi].hide = c.checked; ED.dirty = true; edRenderCanvas() } })
  host.querySelectorAll('.psel').forEach((b) => { b.onclick = () => { ED.sel = { type: 'prop', idx: +b.dataset.pi }; edRender() } })
}
async function edSave() {
  if (!ED.model) return; setStatus('saving…')
  try { const res = await jpost('/api/lib/symbol/save', ED.model); ED.dirty = false; showGround(res); toast('saved ' + res.name + (res.warnings.length ? ' — ' + res.warnings.length + ' style note(s)' : ''), res.warnings.length ? 'warn' : 'ok'); await openEditor(res.lib_id, true); setStatus('saved') }
  catch (e) { setStatus('ready'); if (/changed on disk/.test(e.message)) { if (confirm('This symbol changed on disk since you opened it. Reload (your unsaved edits are lost)?')) openEditor(ED.libId) } else toast(e.message, 'bad') }
}
function showGround(res) { const h = $('eground'); let s = ''; if (res.warnings && res.warnings.length) s += '<div class="note warn">style: ' + res.warnings.map(esc).join(' · ') + '</div>'; else s += '<div class="note ok">saved — passes house symbol-style gate</div>'; if (res.svg) s += '<div class="ed-h">KiCad render (ground truth)</div>' + res.svg; h.innerHTML = s; const im = h.querySelector('svg'); if (im) { im.style.maxWidth = '100%'; im.style.background = '#fff' } }

function onKey(e) {
  if (!$('edWorkspace') || $('edWorkspace').style.display === 'none') return
  const tag = (e.target.tagName || '').toLowerCase(); if (tag === 'input' || tag === 'select' || tag === 'textarea') return
  if ((e.key === 'Delete' || e.key === 'Backspace') && ED.sel) { $('edDel').onclick(); e.preventDefault() }
  else if ((e.ctrlKey || e.metaKey) && e.key === 'z') { e.shiftKey ? $('edRedo').onclick() : $('edUndo').onclick(); e.preventDefault() }
  else if (e.key === 'Escape' && ED.sel) { ED.sel = null; edRender() }
}

onMounted(() => {
  $('edQ').addEventListener('input', () => { clearTimeout(edTimer); edTimer = setTimeout(edSearch, 200) })
  $('edNew').onclick = () => {
    const nm = (prompt('New symbol name (House:):') || '').trim(); if (!nm) return
    ED.model = { lib_id: 'House:' + nm, name: nm, editable: true, base_mtime: null, properties: [{ key: 'Reference', value: 'U', x: 0, y: 5.08, rot: 0, size: 1.27, italic: false, hide: false }, { key: 'Value', value: nm, x: 0, y: -5.08, rot: 0, size: 1.016, italic: true, hide: false }, { key: 'Footprint', value: '', x: 0, y: 0, rot: 0, size: 1.27, italic: false, hide: true }, { key: 'Datasheet', value: '', x: 0, y: 0, rot: 0, size: 1.27, italic: false, hide: true }], units: [{ id: 'unit/0', name: nm + '_1_1', graphics: [], pins: [] }] }
    ED.libId = 'House:' + nm; ED.unit = 0; ED.sel = null; ED.hist = []; ED.hpos = -1; ED.dirty = true; pushHistory()
    $('edPick').style.display = 'none'; $('edWorkspace').style.display = 'block'; edFit(); edRender()
  }
  $('edBack').onclick = () => { if (ED.dirty && !confirm('Discard unsaved edits?')) return; $('edWorkspace').style.display = 'none'; $('edPick').style.display = 'block'; ED.model = null; ED.dirty = false }
  $('edUndo').onclick = () => { if (ED.hpos > 0) { ED.hpos--; restore(ED.hist[ED.hpos]); ED.dirty = true; edRender() } }
  $('edRedo').onclick = () => { if (ED.hpos < ED.hist.length - 1) { ED.hpos++; restore(ED.hist[ED.hpos]); ED.dirty = true; edRender() } }
  $('edZoomIn').onclick = () => { ED.view.s *= 1.25; edRenderCanvas() }
  $('edZoomOut').onclick = () => { ED.view.s /= 1.25; edRenderCanvas() }
  $('edFit').onclick = () => { edFit(); edRenderCanvas() }
  $('edSave').onclick = edSave
  $('edUnit').onchange = (e) => { ED.unit = +e.target.value; ED.sel = null; edRender() }
  $('edTools').querySelectorAll('[data-tool]').forEach((b) => { b.onclick = () => { ED.tool = b.dataset.tool; $('edTools').querySelectorAll('[data-tool]').forEach((x) => x.classList.toggle('on', x === b)) } })
  $('edDel').onclick = () => { if (!ED.sel) return; act(() => { const u = ED.model.units[ED.unit]; if (ED.sel.type === 'pin') u.pins.splice(ED.sel.idx, 1); else if (ED.sel.type === 'gfx') u.graphics.splice(ED.sel.idx, 1); else if (ED.sel.type === 'prop') { const k = ED.model.properties[ED.sel.idx].key; if (k === 'Reference' || k === 'Value') { toast('cannot delete ' + k, 'warn'); return } ED.model.properties.splice(ED.sel.idx, 1) } ED.sel = null }) }
  $('edDup').onclick = () => { const el = selEl(); if (!el) return; act(() => { const c = JSON.parse(JSON.stringify(el)); delete c.id; const u = ED.model.units[ED.unit]; if (ED.sel.type === 'pin') { c.x = snap(c.x + GRIDMM * 2); c.number = nextNum(); u.pins.push(c); ED.sel = { type: 'pin', idx: u.pins.length - 1 } } else if (ED.sel.type === 'gfx') { shiftGfx(c, GRIDMM * 2, -GRIDMM * 2); u.graphics.push(c); ED.sel = { type: 'gfx', idx: u.graphics.length - 1 } } else { c.x = snap(c.x + GRIDMM * 2); ED.model.properties.push(c); ED.sel = { type: 'prop', idx: ED.model.properties.length - 1 } } }) }

  // pointer interaction (pan / pinch / select / move / handle drag)
  const wrap = $('ecanvasWrap'); let ptrs = new Map(), drag = null, pinch = null
  const locMM = (e) => { const r = wrap.getBoundingClientRect(); return toMM(e.clientX - r.left, e.clientY - r.top) }
  wrap.addEventListener('pointerdown', (e) => {
    wrap.setPointerCapture(e.pointerId); ptrs.set(e.pointerId, { x: e.clientX, y: e.clientY })
    if (ptrs.size === 2) { drag = null; const v = [...ptrs.values()]; pinch = { d: Math.hypot(v[0].x - v[1].x, v[0].y - v[1].y), s: ED.view.s, mx: (v[0].x + v[1].x) / 2, my: (v[0].y + v[1].y) / 2, ox: ED.view.ox, oy: ED.view.oy }; return }
    if (ED.tool !== 'select') { addAt(locMM(e)); drag = null; return }
    const mm = locMM(e), HT = HTmm()
    if (ED.sel) { for (const h of handles()) if (d2(mm, [h.x, h.y]) < HT) { drag = { mode: 'handle', role: h.role, start: mm, orig: JSON.parse(JSON.stringify(selEl())) }; pushHistory(); return } }
    const u = ED.model.units[ED.unit]
    for (let i = u.pins.length - 1; i >= 0; i--) { const [a, b] = pinSeg(u.pins[i]); if (distSeg(mm, a, b) < HT) { ED.sel = { type: 'pin', idx: i }; drag = { mode: 'move', start: mm, orig: JSON.parse(JSON.stringify(u.pins[i])) }; pushHistory(); edRender(); return } }
    for (let i = u.graphics.length - 1; i >= 0; i--) { if (hitGfx(u.graphics[i], mm)) { ED.sel = { type: 'gfx', idx: i }; drag = { mode: 'move', start: mm, orig: JSON.parse(JSON.stringify(u.graphics[i])) }; pushHistory(); edRender(); return } }
    for (let i = ED.model.properties.length - 1; i >= 0; i--) { const p = ED.model.properties[i]; if (!p.hide && d2(mm, [p.x, p.y]) < HT * 1.6) { ED.sel = { type: 'prop', idx: i }; drag = { mode: 'move', start: mm, orig: JSON.parse(JSON.stringify(p)) }; pushHistory(); edRender(); return } }
    ED.sel = null; drag = { mode: 'pan', lx: e.clientX, ly: e.clientY }; edRender()
  })
  wrap.addEventListener('pointermove', (e) => {
    if (!ptrs.has(e.pointerId)) return; ptrs.set(e.pointerId, { x: e.clientX, y: e.clientY })
    if (pinch && ptrs.size >= 2) { const v = [...ptrs.values()]; const nd = Math.hypot(v[0].x - v[1].x, v[0].y - v[1].y); const k = nd / (pinch.d || 1); const r = wrap.getBoundingClientRect(); const cx = pinch.mx - r.left, cy = pinch.my - r.top; ED.view.s = Math.max(1, pinch.s * k); ED.view.ox = cx - (cx - pinch.ox) * k; ED.view.oy = cy - (cy - pinch.oy) * k; edRenderCanvas(); return }
    if (!drag) return
    if (drag.mode === 'pan') { ED.view.ox += e.clientX - drag.lx; ED.view.oy += e.clientY - drag.ly; drag.lx = e.clientX; drag.ly = e.clientY; edRenderCanvas(); return }
    const mm = locMM(e), dx = mm[0] - drag.start[0], dy = mm[1] - drag.start[1]
    if (drag.mode === 'move') applyMove(drag.orig, dx, dy); else applyHandle(drag.role, drag.orig, mm)
    edRenderCanvas()
  })
  const end = (e) => { ptrs.delete(e.pointerId); if (ptrs.size < 2) pinch = null; if (drag && drag.mode !== 'pan') { ED.dirty = true; edRender() } drag = null }
  wrap.addEventListener('pointerup', end); wrap.addEventListener('pointercancel', end)

  document.addEventListener('keydown', onKey)
})
onUnmounted(() => document.removeEventListener('keydown', onKey))
</script>

<template>
  <div class="symed h-full overflow-auto p-3">
    <div id="edPick">
      <div class="card">
        <h2 class="text-base m-0 mb-2">Graphical symbol editor <span class="muted" style="font-weight:400">— pick a House symbol to edit, or a stock symbol to clone &amp; edit</span></h2>
        <div class="row"><input id="edQ" placeholder="search symbols to edit — House (editable) or stock (clone)"><button id="edNew" class="primary">＋ New blank</button></div>
        <div class="res" id="edResults"><div class="muted" style="padding:8px">Type to search. House symbols open directly; stock symbols are cloned into House first.</div></div>
      </div>
    </div>
    <div id="edWorkspace" style="display:none">
      <div class="ed-bar">
        <button class="ghost" id="edBack">‹ pick</button>
        <b id="edName" class="id" style="color:var(--accent)">—</b>
        <span class="muted">unit</span><select id="edUnit" style="width:auto"></select>
        <span id="edStatus" class="muted"></span>
        <span class="sp"></span>
        <button id="edUndo" title="undo" disabled>↶</button>
        <button id="edRedo" title="redo" disabled>↷</button>
        <button id="edZoomOut">－</button><button id="edFit">fit</button><button id="edZoomIn">＋</button>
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
        <button id="edDup" title="duplicate" disabled>⧉ dup</button>
        <button id="edDel" title="delete" disabled>🗑 del</button>
      </div>
      <div class="ed-main">
        <div>
          <div id="ecanvasWrap"><svg id="ecanvas" xmlns="http://www.w3.org/2000/svg"></svg>
            <div id="edHint" class="muted">select a tool, then tap the canvas to add · tap an element to edit · drag to move · two-finger pinch to zoom</div></div>
          <div id="eground"></div>
        </div>
        <div id="einspect"><div class="muted">Nothing selected. Tap an element, or use the Symbol panel below.</div>
          <div id="edSymPanel"></div></div>
      </div>
    </div>
    <div id="edToasts" class="edtoasts"></div>
  </div>
</template>

<style>
.symed { --accent:#7fa8d8; --line:#34363b; --panel:#232427; --panel2:#2d2f34; --dim:#8a8f98; --fg:#d4d7dd; }
.symed input, .symed select, .symed button { background:var(--panel2); color:var(--fg); border:1px solid var(--line); border-radius:6px; padding:5px 8px; font:inherit }
.symed button { cursor:pointer } .symed button:hover { background:#383b41 }
.symed button.primary { background:#1e2a38; border-color:var(--accent); color:#fff }
.symed button.ghost { background:transparent }
.symed .card { background:var(--panel); border:1px solid var(--line); border-radius:8px; padding:12px }
.symed .row { display:flex; gap:8px } .symed .row input { flex:1 }
.symed .muted { color:var(--dim) } .symed .sp { flex:1 }
.symed .res { max-height:52vh; overflow:auto; margin-top:8px }
.symed .hit { padding:7px 8px; border:1px solid transparent; border-radius:7px; cursor:pointer; display:flex; gap:8px; align-items:baseline }
.symed .hit:hover { border-color:var(--accent); background:var(--panel2) }
.symed .hit .id { font-weight:600 } .symed .hit .d { color:var(--dim); font-size:12px }
.symed .tag { font-size:10px; border:1px solid var(--line); border-radius:10px; padding:1px 6px; color:var(--dim) }
.symed .tag.house { color:#5fd38d; border-color:#5fd38d55 }
.ed-bar { display:flex; gap:8px; align-items:center; flex-wrap:wrap; margin-bottom:8px }
.ed-tools { display:flex; gap:4px; align-items:center; flex-wrap:wrap; margin-bottom:8px }
.ed-tools button { padding:6px 10px }
.ed-tools button.on { background:var(--accent); color:#08203a; border-color:var(--accent); font-weight:600 }
.ed-main { display:grid; grid-template-columns:1fr 320px; gap:10px; align-items:start }
@media(max-width:820px){ .ed-main { grid-template-columns:1fr } }
#ecanvasWrap { position:relative; background:#0e0f12; border:1px solid var(--line); border-radius:8px; height:62vh; overflow:hidden; touch-action:none; user-select:none }
#ecanvas { width:100%; height:100%; display:block }
#edHint { position:absolute; left:8px; bottom:6px; right:8px; color:#9aa3ad; pointer-events:none; background:#0e0f12d0; border-radius:5px; padding:2px 5px; font-size:12px }
#einspect { background:var(--panel); border:1px solid var(--line); border-radius:8px; padding:10px; max-height:62vh; overflow:auto }
.ed-f { margin:5px 0 } .ed-f>label { font-size:11px; color:var(--dim); display:block; margin:0 0 2px }
.ed-f input, .ed-f select { width:100% }
.ed-g2 { display:grid; grid-template-columns:1fr 1fr; gap:6px } .ed-g3 { display:grid; grid-template-columns:1fr 1fr 1fr; gap:6px }
.ed-h { font-size:12px; text-transform:uppercase; letter-spacing:.05em; color:var(--dim); margin:10px 0 4px; display:flex; align-items:center; gap:6px }
.ed-chk { display:flex; align-items:center; gap:6px; font-size:12px } .ed-chk input { width:auto }
#edSymPanel .prow { display:flex; gap:6px; align-items:center; border-bottom:1px solid var(--line); padding:4px 0; font-size:12px }
#edSymPanel .prow .pk { width:84px; flex:none; color:var(--dim); overflow:hidden; text-overflow:ellipsis }
#edSymPanel .prow .pval { flex:1 }
#eground svg, #eground img { display:block; max-width:100%; background:#fff; border:1px solid var(--line); border-radius:8px; padding:6px; margin-top:6px }
#eground .note { padding:6px 10px; border-radius:6px; margin-top:6px; font-size:12px }
#eground .note.ok { color:#5fd38d } #eground .note.warn { color:#ffcc66 }
.edtoasts { position:fixed; right:16px; bottom:16px; z-index:60; display:flex; flex-direction:column; gap:6px }
.edtoast { background:var(--panel); border:1px solid var(--line); border-radius:8px; padding:8px 12px; font-size:13px }
.edtoast.ok { border-color:#5fd38d55 } .edtoast.warn { border-color:#ffcc6655; color:#ffcc66 } .edtoast.bad { border-color:#ff7b7b55; color:#ff7b7b }
</style>
