<script setup>
import { ref, reactive, computed, watch, onMounted, onBeforeUnmount, inject } from 'vue'
import { getJSON, sendJSON, boardUrl } from '../../api'
import { useLive } from '../../stores/live'
import PartSearch from './PartSearch.vue'
import DatasheetImportInline from './DatasheetImportInline.vue'

const bomCache = new Map()           // bid -> last loaded/mutated BOM payload

const props = defineProps({ bid: String })
const live = useLive()
const nav = inject('nav', null)                 // Datasheet deep-link bus (App provides it)

// ── datasheet facet (merged in from the old Parts tab) ──
const lightbox = ref(null)
const pins = reactive({})                        // slug -> { loading, data?, error? }
const SECLABEL = { 'abs-max': 'Abs-max', 'typical-app': 'Typical app', layout: 'Layout' }
const confColor = { medium: 'text-ok', low: 'text-warn', none: 'text-err' }
function figUrl(slug, path) {
  return boardUrl(props.bid, `ds-figure.png?slug=${encodeURIComponent(slug)}&path=${encodeURIComponent(path)}`)
}
function pageThumb(ds) { return boardUrl(props.bid, `datasheet.png?ds=${ds.dsidx}&page=${ds.sections.pinout}`) }
function pinoutPage(ds) { return ds.pinouts?.[0]?.page || ds.sections?.pinout || 1 }
function openDS(ds, page) { if (ds?.dsidx != null && nav) nav.openDatasheet(ds.dsidx, page || 1) }
async function importedDatasheet() { await load({ force: true }) }
async function togglePins(ds) {
  const slug = ds.slug
  if (pins[slug]) { delete pins[slug]; return }
  const pkg = ds.packages?.length === 1 ? ds.packages[0] : ''
  pins[slug] = { loading: true }
  try {
    pins[slug] = { loading: false,
      data: await getJSON(boardUrl(props.bid, `part/pins?slug=${encodeURIComponent(slug)}${pkg ? '&package=' + encodeURIComponent(pkg) : ''}`)) }
  } catch (e) { pins[slug] = { loading: false, error: String(e) } }
}

const data = ref(props.bid ? (bomCache.get(props.bid) || null) : null)
const err = ref('')
const q = ref('')
const filter = ref('all')            // all | mismatch | orient | needalts | risk
const boards = ref(1)                // cost/cart quantity multiplier (panelized/production runs)
const expanded = reactive({})        // group -> bool
const draft = reactive({})           // group -> { mpn, lcsc, reason }
const enrichDraft = reactive({})     // group -> mpn being enriched
const liveData = reactive({})        // group -> { live, offers } from the last enrich (ephemeral)
const busy = ref(false)
const enriching = reactive({})       // group -> bool: per-line enrich spinner
const enrichFlash = reactive({})     // group -> { ok, msg }: transient per-line status
const bulk = reactive({ running: false, done: 0, total: 0, notFound: 0, failed: 0, cancel: false, current: '' })
const supplierRun = reactive({ running: false, done: 0, total: 0, reorder: 0, promote: 0, none: 0, cancel: false, supplier: '' })

function flashEnrich(g, ok, msg) {
  enrichFlash[g] = { ok, msg }
  setTimeout(() => { if (enrichFlash[g]?.msg === msg) delete enrichFlash[g] }, ok ? 5000 : 8000)
}

function setBomData(next) {
  data.value = next
  if (props.bid && next) bomCache.set(props.bid, next)
}
async function load({ force = false } = {}) {
  if (!props.bid) return
  const cached = bomCache.get(props.bid)
  if (cached && !force) { data.value = cached; err.value = ''; return }
  try { setBomData(await getJSON(boardUrl(props.bid, 'bom'))); err.value = '' }
  catch (e) { err.value = String(e); setBomData({ rows: [], summary: {} }) }
}
onMounted(load)
watch(() => props.bid, load)
watch(() => live.pcbMtime, () => load({ force: true }))
watch(() => live.schMtime, () => load({ force: true }))
watch(() => live.partsEpoch, () => load({ force: true }))   // datasheet ingest/fetch → refresh the datasheet facet

const toolMenu = ref(false)          // mobile: BOM actions (enrich all / download) menu
function onToolClick(e) { if (!e.target.closest?.('[data-bommenu]')) toolMenu.value = false }
onMounted(() => document.addEventListener('click', onToolClick))
onBeforeUnmount(() => document.removeEventListener('click', onToolClick))

const sum = computed(() => data.value?.summary || {})
const cost = computed(() => sum.value.cost || {})
const risk = computed(() => sum.value.risk || {})
const nBoards = computed(() => Math.max(Math.floor(Number(boards.value) || 1), 1))
// The BOM-wide preferred supplier = the one most lines currently prefer (drives the select).
const currentSupplier = computed(() => {
  const c = {}
  for (const r of (data.value?.rows || [])) {
    const p = r.sourcing?.preferred_supplier
    if (p) c[p] = (c[p] || 0) + 1
  }
  return Object.entries(c).sort((a, b) => b[1] - a[1])[0]?.[0] || ''
})
// Board totals are per single board; the multiplier scales the estimate + cart quantities.
const total1 = computed(() => (cost.value.total_1 || 0) * nBoards.value)
const total100 = computed(() => (cost.value.total_100 || 0) * nBoards.value)
function cartUrl(dist) { return boardUrl(props.bid, `bom/cart.csv?dist=${dist}&boards=${nBoards.value}`) }

const rows = computed(() => {
  const s = q.value.trim().toLowerCase()
  return (data.value?.rows || []).filter((r) => {
    if (filter.value === 'mismatch' && r.value_check !== 'mismatch') return false
    if (filter.value === 'orient' && !r.orientation_sensitive) return false
    if (filter.value === 'needalts' && r.alternates.length) return false
    if (filter.value === 'risk' && !r.risk?.level) return false
    if (filter.value === 'nosrc' && r.sourcing?.mpn) return false
    if (filter.value === 'nods' && r.datasheet) return false
    if (s) {
      const hay = `${r.value} ${r.footprint} ${r.lcsc} ${r.mpn} ${r.designators.map((d) => d.ref).join(' ')}`
      if (!hay.toLowerCase().includes(s)) return false
    }
    return true
  })
})

const VC = {
  match: { sym: '✓', cls: 'text-ok', label: 'match' },
  'format-diff': { sym: '≈', cls: 'text-warn', label: 'format diff' },
  mismatch: { sym: '✗', cls: 'text-err', label: 'mismatch' },
}
function toggle(g) {
  expanded[g] = !expanded[g]
  if (expanded[g] && !draft[g]) draft[g] = { mpn: '', lcsc: '', reason: '' }
  if (expanded[g] && enrichDraft[g] === undefined) {
    const r = (data.value?.rows || []).find((x) => x.group === g)
    enrichDraft[g] = r?.sourcing?.mpn || r?.mpn || ''
  }
}
// Open the detail without ever collapsing — used by the Check / Alts cell buttons so a
// click on them reliably reveals the row (rather than toggling it shut).
function openRow(g) { if (!expanded[g]) toggle(g) }

// ── live enrichment: resolve MPN from LCSC (if blank) then DigiKey → Mouser + LCSC ──
async function enrich(r) {
  const mpn = (enrichDraft[r.group] || '').trim()
  const lcsc = r.lcsc || ''
  if (!mpn && !lcsc) return
  enriching[r.group] = true; delete enrichFlash[r.group]; err.value = ''
  try {
    const resp = await sendJSON(boardUrl(props.bid, 'bom/enrich'), 'POST', { group: r.group, mpn, lcsc })
    setBomData({ rows: resp.rows, summary: resp.summary })
    const res = resp.result
    if (res?.found) {
      liveData[r.group] = { live: res.live, offers: res.offers }
      if (res.resolved_mpn) enrichDraft[r.group] = res.resolved_mpn   // reflect the resolved MPN
      const dists = (res.offers || []).map((o) => o.distributor).join(' · ') || 'catalog'
      flashEnrich(r.group, true, `sourced · ${dists}`)
    } else {
      flashEnrich(r.group, false, res?.reason || `no result for ${mpn || ('LCSC ' + lcsc)}`)
    }
  } catch (e) { flashEnrich(r.group, false, String(e)) } finally { enriching[r.group] = false }
}

// ── bulk: source every unsourced line straight from its LCSC# (sequential, cancelable) ──
const unsourcedWithLcsc = computed(() =>
  (data.value?.rows || []).filter((r) => !r.sourcing?.mpn && r.lcsc))
async function enrichAll() {
  const targets = unsourcedWithLcsc.value
  if (!targets.length || bulk.running) return
  Object.assign(bulk, { running: true, done: 0, total: targets.length, notFound: 0, failed: 0, cancel: false, current: '' })
  err.value = ''
  for (const r of targets) {
    if (bulk.cancel) break
    bulk.current = r.value || r.lcsc || r.group
    try {
      const resp = await sendJSON(boardUrl(props.bid, 'bom/enrich'), 'POST', { group: r.group, lcsc: r.lcsc })
      setBomData({ rows: resp.rows, summary: resp.summary })
      const res = resp.result
      if (res?.found) { if (res.live) liveData[r.group] = { live: res.live, offers: res.offers } }
      else bulk.notFound++
    } catch (e) { bulk.failed++ }
    bulk.done++
  }
  bulk.current = ''
  bulk.running = false
}

// ── BOM-wide preferred supplier: per line reorder-or-swap, looped with progress ──
async function applySupplier(supplier) {
  if (!supplier || supplierRun.running) return
  const targets = (data.value?.rows || []).filter((r) => r.sourcing?.mpn || r.lcsc)
  Object.assign(supplierRun, { running: true, done: 0, total: targets.length, reorder: 0, promote: 0, none: 0, cancel: false, supplier })
  err.value = ''
  for (const r of targets) {
    if (supplierRun.cancel) break
    try {
      const resp = await sendJSON(boardUrl(props.bid, 'bom/apply-supplier'), 'POST', { group: r.group, supplier })
      setBomData({ rows: resp.rows, summary: resp.summary })   // reflects each swap live
      const act = resp.result?.action
      if (act === 'reorder') supplierRun.reorder++
      else if (act === 'promote') supplierRun.promote++
      else supplierRun.none++
    } catch (e) { supplierRun.none++ }
    supplierRun.done++
  }
  supplierRun.running = false
}
// ── work-through queue: step each unsourced line, JLC-Basic suggestion + search, assign ──
const unsourced = computed(() => (data.value?.rows || []).filter((r) => !r.sourcing?.mpn))
const queue = reactive({ open: false, groups: [], i: 0, basic: null, basicBusy: false, busy: false })
const queueRow = computed(() => (data.value?.rows || []).find((r) => r.group === queue.groups[queue.i]))

function startQueue() {
  const g = unsourced.value.map((r) => r.group)
  if (!g.length) return
  Object.assign(queue, { open: true, groups: g, i: 0, basic: null })
  loadBasic()
}
async function loadBasic() {
  queue.basic = null
  const r = queueRow.value
  const kind = r ? valueKind(r) : ''
  if (!kind) return                       // non-passive → no Basic match, use the search
  queue.basicBusy = true
  try {
    const resp = await sendJSON(boardUrl(props.bid, 'bom/basic-suggest'), 'POST',
      { value: r.value, kind, package: pkgHint(r) })
    if (queueRow.value?.group === r.group) queue.basic = resp.match   // ignore stale responses
  } catch (e) { /* no suggestion */ } finally { queue.basicBusy = false }
}
function queueNext() {
  if (queue.i + 1 >= queue.groups.length) { queue.open = false; return }
  queue.i++; loadBasic()
}
async function assignPrimary(mpn, lcsc) {
  const r = queueRow.value
  if (!r || !mpn || queue.busy) return
  queue.busy = true; err.value = ''
  try {
    const resp = await sendJSON(boardUrl(props.bid, 'bom/enrich'), 'POST', { group: r.group, mpn, lcsc: lcsc || '' })
    setBomData({ rows: resp.rows, summary: resp.summary })
    queueNext()
  } catch (e) { err.value = String(e) } finally { queue.busy = false }
}

// Product-page URL for a distributor offer. Live/committed offers carry an exact url;
// otherwise fall back to a distributor search on the part number (covers committed LCSC,
// which stores only the C-number).
function distUrl(o) {
  if (o.url) return o.url
  const q = encodeURIComponent(o.dpn || '')
  if (!q) return ''
  if (o.distributor === 'LCSC') return `https://www.lcsc.com/search?q=${q}`
  if (o.distributor === 'DigiKey') return `https://www.digikey.com/en/products/result?keywords=${q}`
  if (o.distributor === 'Mouser') return `https://www.mouser.com/c/?q=${q}`
  return ''
}
const money = (v) => (v == null ? '—' : '$' + Number(v).toFixed(v < 1 ? 4 : 2))
const stockFmt = (v) => (v == null ? '?' : Number(v).toLocaleString())
const LIFE = { Active: 'text-ok', NRND: 'text-warn', EOL: 'text-err', Obsolete: 'text-err' }

// Committed distributor offers (no live stock/price) — shown on reload until re-enriched.
// Deduped by distributor: a fab-only part has preferred_distributor === 'LCSC', so the
// explicit LCSC row would otherwise double it.
function fallbackOffers(r) {
  const s = r.sourcing || {}
  const out = []
  const seen = new Set()
  const add = (distributor, dpn, url) => {
    if (!distributor || seen.has(distributor)) return
    seen.add(distributor); out.push({ distributor, dpn, url })
  }
  add(s.preferred_distributor, s.preferred_dpn, s.distributor_url)
  add(s.distributor_2, s.dpn_2, s.distributor_2_url)
  if (s.lcsc || r.lcsc) add('LCSC', s.lcsc || r.lcsc, s.lcsc_url)
  return out
}
// Don't list the current primary among the alternates (it can appear there after a promote,
// or as a library seed that matches the chosen part).
const primaryMpn = (r) => (r.sourcing?.mpn || r.mpn || '').toLowerCase()
const userAlts = (r) => r.alternates.filter((a) => a.source === 'user' && a.mpn.toLowerCase() !== primaryMpn(r))
const libAlts = (r) => r.alternates.filter((a) => a.source === 'approved' && a.mpn.toLowerCase() !== primaryMpn(r))
function orientUrl(ref) { return boardUrl(props.bid, `part/orient.svg?ref=${encodeURIComponent(ref)}`) }
// Product photo for the chosen MPN (cached locally on first view; LCSC# as fallback).
function partImg(r) {
  const mpn = r.sourcing?.mpn || r.mpn || ''
  return boardUrl(props.bid, `part/image?mpn=${encodeURIComponent(mpn)}&lcsc=${encodeURIComponent(r.lcsc || '')}`)
}
const hideImg = (e) => { e.target.style.display = 'none' }
// A short "what is this" label after the value: the enriched distributor description when
// we have it (richer — e.g. "USB ESD protection"), else the designator-derived part type.
const typeLabel = (r) => (r.sourcing?.description || r.type || '')
// R/C/L kind (from the derived type) → lets the alternate search parse the value string for a
// line that has no part number, instead of a fuzzy keyword search.
const _KIND = { Resistor: 'resistor', Capacitor: 'capacitor', Inductor: 'inductor' }
const valueKind = (r) => _KIND[r.type] || ''

// ── alternates editing (persists to .cockpit/bom_alternates.json) ──
async function saveAlts(r, list) {
  busy.value = true
  try { setBomData(await sendJSON(boardUrl(props.bid, 'bom/alternates'), 'PUT', { group: r.group, alternates: list })) }
  catch (e) { err.value = String(e) }
  finally { busy.value = false }
}
function addAlt(r) {
  const d = draft[r.group] || {}
  const mpn = (d.mpn || '').trim()
  if (!mpn) return
  const list = [...userAlts(r).map(({ mpn, lcsc, reason }) => ({ mpn, lcsc, reason })),
                { mpn, lcsc: (d.lcsc || '').trim(), reason: (d.reason || '').trim() }]
  draft[r.group] = { mpn: '', lcsc: '', reason: '' }
  saveAlts(r, list)
}
function removeAlt(r, mpn) {
  saveAlts(r, userAlts(r).filter((a) => a.mpn !== mpn).map(({ mpn, lcsc, reason }) => ({ mpn, lcsc, reason })))
}

// ── find alternates: the shared PartSearch component (addable, auto-prefilled from the part) ──
const findOpen = reactive({})     // group -> bool
function toggleFind(r) { findOpen[r.group] = !findOpen[r.group] }
function onAddAlt(r, c) {          // PartSearch emitted a candidate → append it as an alternate
  if (userAlts(r).some((a) => a.mpn === c.mpn)) return
  saveAlts(r, [...userAlts(r).map(({ mpn, lcsc, reason }) => ({ mpn, lcsc, reason })),
              { mpn: c.mpn, lcsc: '', reason: `${c.manufacturer} · ${c.package}`.trim() }])
}
// Build the alternate-search prefill from the CAD footprint (consistent) rather than the
// enriched package_size (which for LCSC-resolved parts is often the raw footprint name).
// A type word from the designator keeps the search in one category so facets/auto-refine work.
const _EIA = /_(\d{4})_\d+Metric\b/                                   // C_0402_1005Metric → 0402
const _NAMED = /\b(SOT-?\d+(?:-\d+)?|SOIC-?\d+|S?SOP-?\d+|TSSOP-?\d+|MSOP-?\d+|QFN-?\d+|DFN-?\d+|[TL]QFP-?\d+|SMA|SMB|SMC|DO-?\d+[A-Z]*|TO-?\d+(?:-\d+)?)\b/i
function pkgHint(r) {
  const fp = r.footprint || ''
  const eia = fp.match(_EIA); if (eia) return eia[1]
  const named = fp.match(_NAMED); if (named) return named[1]
  const ps = (r.sourcing?.package_size || '').trim()
  return /_|[LWH]\d/.test(ps) ? '' : ps                              // reject a footprint-ish package_size
}
const _TYPE = { R: 'resistor', C: 'capacitor', L: 'inductor', D: 'diode', FB: 'ferrite bead' }
function typeHint(r) {
  const p = (r.designators?.[0]?.ref || '').match(/^[A-Z]+/)
  return _TYPE[p ? p[0] : ''] || ''
}
const findQuery = (r) => [r.value, pkgHint(r), typeHint(r)].filter(Boolean).join(' ').trim()

// ── per-alternate live comparison: preview-enrich the primary + each alternate, no persist ──
const compare = reactive({})       // group -> { running, done, total, rows:[{mpn,kind,lifecycle,offers,ds,notFound}] }
const CMP_DISTS = ['DigiKey', 'Mouser', 'LCSC']
const offerFor = (row, dist) => (row.offers || []).find((o) => o.distributor === dist)
async function compareAll(r) {
  const parts = []
  if (r.sourcing?.mpn) parts.push({ mpn: r.sourcing.mpn, lcsc: r.lcsc, kind: 'primary' })
  else if (r.lcsc) parts.push({ mpn: '', lcsc: r.lcsc, kind: 'primary' })
  for (const a of r.alternates) parts.push({ mpn: a.mpn, lcsc: a.lcsc, kind: 'alt' })
  if (parts.length < 2) return
  compare[r.group] = { running: true, done: 0, total: parts.length, rows: [] }
  const rows = []
  for (const p of parts) {
    try {
      const resp = await sendJSON(boardUrl(props.bid, 'bom/preview'), 'POST', { mpn: p.mpn, lcsc: p.lcsc })
      if (resp.found) rows.push({ mpn: resp.resolved_mpn || p.mpn, kind: p.kind, lifecycle: resp.part.lifecycle, offers: resp.offers, ds: resp.part.datasheet_url })
      else rows.push({ mpn: p.mpn || p.lcsc, kind: p.kind, notFound: true })
    } catch { rows.push({ mpn: p.mpn || p.lcsc, kind: p.kind, error: true }) }
    compare[r.group].done++
    compare[r.group].rows = [...rows]
  }
  compare[r.group].running = false
}
// Make an alternate the primary part; the backend demotes the current primary into the
// alternates (a swap). `lcsc` carries the alt's fab PN so the new primary keeps its LCSC#.
async function promote(r, mpn, lcsc = '') {
  if (!mpn || busy.value) return
  busy.value = true; err.value = ''
  try {
    const resp = await sendJSON(boardUrl(props.bid, 'bom/promote'), 'POST', { group: r.group, mpn, lcsc })
    setBomData({ rows: resp.rows, summary: resp.summary })
    if (resp.result?.found) { liveData[r.group] = { live: resp.result.live, offers: resp.result.offers }; enrichDraft[r.group] = resp.result.resolved_mpn || mpn }
    else err.value = resp.result?.reason || `could not source ${mpn}`
  } catch (e) { err.value = String(e) } finally { busy.value = false }
}
// Compare-table "use" only has the MPN; look up the alt's LCSC# so it isn't dropped.
const promoteRow = (r, mpn) => promote(r, mpn, (r.alternates.find((a) => a.mpn === mpn) || {}).lcsc || '')
</script>

<template>
  <div class="h-full flex flex-col">
    <!-- header: summary + filters + export -->
    <div class="relative flex items-center gap-2 sm:gap-3 flex-wrap px-2.5 py-1.5 sm:px-3.5 sm:py-2 bg-head border-b border-line text-xs">
      <span class="text-muted uppercase tracking-wider">BOM</span>
      <span><b class="text-fg">{{ sum.parts || 0 }}</b> parts · <b class="text-fg">{{ sum.lines || 0 }}</b> lines</span>
      <span :class="sum.value_mismatches ? 'text-err' : 'text-muted'">
        <b>{{ sum.value_mismatches || 0 }}</b> value mismatch<span v-if="sum.sch_pcb_mismatches">
          (<b>{{ sum.sch_pcb_mismatches }}</b> sch↔pcb)</span>
      </span>
      <span class="text-muted"><b class="text-warn">{{ sum.orientation_sensitive || 0 }}</b> orient-sensitive</span>
      <span class="text-muted"><b :class="sum.unsourced_lines ? 'text-info' : 'text-ok'">{{ sum.sourced_lines || 0 }}</b>/{{ sum.lines || 0 }} sourced</span>
      <span class="text-muted"><b :class="sum.without_datasheet ? 'text-warn' : 'text-ok'">{{ sum.with_datasheet || 0 }}</b>/{{ sum.lines || 0 }} datasheet</span>
      <!-- board cost estimate (last-known prices from the sourcing cache; enrich to refresh) -->
      <span v-if="cost.priced_lines" class="text-muted whitespace-nowrap"
            :title="`extended cost of ${cost.priced_lines}/${sum.lines} priced lines from last-known distributor prices${cost.unpriced_lines ? ' — ' + cost.unpriced_lines + ' line(s) not yet priced (enrich to include)' : ''}`">
        ≈ <b class="text-fg">{{ money(total1) }}</b><span class="text-[10px]"> @1</span>
        · <b class="text-fg">{{ money(total100) }}</b><span class="text-[10px]"> @100</span>
        <span v-if="cost.unpriced_lines" class="text-warn">·{{ cost.unpriced_lines }}?</span>
      </span>
      <!-- sourcing risk (lifecycle + single-source), clickable → filter to at-risk lines -->
      <button v-if="risk.at_risk" @click="filter = 'risk'"
              class="badge border-warn text-warn gap-1 cursor-pointer hover:bg-[#383b41]"
              :title="`${risk.lifecycle} lifecycle-risk · ${risk.single_source} single-source — click to filter`">
        ⚠ <b>{{ risk.at_risk }}</b> at risk
      </button>
      <span class="hidden sm:block flex-1"></span>
      <!-- filter chips: a single horizontal-scroll row on mobile, wrap on desktop -->
      <div class="order-last w-full sm:order-none sm:w-auto flex gap-1 flex-nowrap overflow-x-auto sm:flex-wrap sm:overflow-visible -mx-2.5 px-2.5 sm:mx-0 sm:px-0">
        <button v-for="f in ['all', 'mismatch', 'orient', 'risk', 'needalts', 'nosrc', 'nods']" :key="f" @click="filter = f"
                class="chip shrink-0" :class="filter === f ? 'border-info text-fg' : 'text-muted'">
          {{ { all: 'All', mismatch: 'Mismatches', orient: 'Orient', risk: 'At risk', needalts: 'Need alts', nosrc: 'Unsourced', nods: 'No datasheet' }[f] }}
        </button>
      </div>
      <input v-model="q" type="search" placeholder="filter…"
             class="bg-[#2d2f34] border border-line rounded-md px-2.5 py-1.5 flex-1 sm:flex-none w-auto sm:w-[140px]" />
      <!-- actions: inline on ≥sm, behind a ⋯ menu on mobile -->
      <button data-bommenu class="sm:hidden btn !px-2.5" @click.stop="toolMenu = !toolMenu" title="BOM actions">⋯</button>
      <div data-bommenu :class="toolMenu ? 'flex' : 'hidden'"
           class="sm:!flex flex-col items-stretch gap-2 absolute right-2 top-full z-30 p-2 bg-panel border border-line rounded-md shadow-lg min-w-[190px]
                  sm:static sm:flex-row sm:items-center sm:gap-3 sm:p-0 sm:border-0 sm:shadow-none sm:min-w-0 sm:bg-transparent">
        <button v-if="unsourced.length" class="btn btn-primary" @click="startQueue(); toolMenu = false"
                :title="`work through ${unsourced.length} unsourced line(s): JLC Basic suggestion + parametric search`">
          Source unsourced <span class="opacity-80">({{ unsourced.length }})</span>
        </button>
        <button v-if="!bulk.running && unsourcedWithLcsc.length" class="btn" @click="enrichAll(); toolMenu = false"
                :title="`resolve MPN + pull DigiKey/Mouser/LCSC for ${unsourcedWithLcsc.length} unsourced lines`">
          Enrich all from LCSC ⟳ <span class="text-muted">({{ unsourcedWithLcsc.length }})</span>
        </button>
        <!-- prefer a supplier BOM-wide: reorder where the part is carried, else promote an alt -->
        <label class="inline-flex items-center gap-1 text-muted whitespace-nowrap"
               title="prefer a supplier across the BOM — reorder each line to it where the part is carried, else promote an alternate that is">
          Prefer
          <select :value="currentSupplier" :disabled="supplierRun.running"
                  @change="applySupplier($event.target.value); toolMenu = false"
                  class="bg-[#2d2f34] border border-line rounded px-1.5 py-1 text-xs">
            <option value="">—</option>
            <option value="DigiKey">DigiKey</option>
            <option value="Mouser">Mouser</option>
            <option value="LCSC">LCSC</option>
          </select>
        </label>
        <!-- board quantity multiplier: scales the cost estimate + cart quantities -->
        <label class="inline-flex items-center gap-1 text-muted whitespace-nowrap" title="scale cost + cart quantities by board count">
          ×<input v-model.number="boards" type="number" min="1" max="10000"
                  class="bg-[#2d2f34] border border-line rounded px-1.5 py-1 w-[54px] text-xs" /> boards
        </label>
        <a :href="boardUrl(bid, 'bom.csv')" class="btn" download @click="toolMenu = false">Fab BOM ↓</a>
        <!-- distributor cart / BOM-upload CSVs -->
        <span class="inline-flex items-center gap-1">
          <span class="text-muted text-[10px] uppercase">Cart</span>
          <a :href="cartUrl('digikey')" class="chip border-info text-info" download @click="toolMenu = false"
             title="DigiKey cart-upload CSV (Quantity, Part Number)">DigiKey ↓</a>
          <a :href="cartUrl('mouser')" class="chip border-info text-info" download @click="toolMenu = false"
             title="Mouser BOM-upload CSV">Mouser ↓</a>
          <a :href="cartUrl('lcsc')" class="chip border-info text-info" download @click="toolMenu = false"
             title="LCSC / JLCPCB BOM-upload CSV">LCSC ↓</a>
        </span>
      </div>
    </div>

    <!-- bulk enrichment progress -->
    <div v-if="bulk.running || bulk.done" class="flex items-center gap-2.5 flex-wrap px-3.5 py-1.5 bg-panel border-b border-line text-xs">
      <span v-if="bulk.running" class="inline-block w-3.5 h-3.5 border-2 border-info border-t-transparent rounded-full animate-spin"></span>
      <span v-else class="text-ok">✓</span>
      <span class="text-muted min-w-0 truncate max-w-[45%]">
        {{ bulk.running ? (bulk.current ? 'Sourcing ' + bulk.current + '…' : 'Sourcing from LCSC…') : 'Sourced' }}
      </span>
      <div class="flex-1 min-w-[80px] max-w-[280px] h-1.5 bg-[#2d2f34] rounded-full overflow-hidden">
        <div class="h-full bg-info transition-all duration-300" :style="{ width: (100 * bulk.done / Math.max(bulk.total, 1)) + '%' }"></div>
      </div>
      <span class="font-mono"><b class="text-fg">{{ bulk.done }}</b>/{{ bulk.total }}</span>
      <span v-if="bulk.notFound" class="text-warn">{{ bulk.notFound }} no MPN</span>
      <span v-if="bulk.failed" class="text-err">{{ bulk.failed }} failed</span>
      <button v-if="bulk.running" class="chip border-err text-err" @click="bulk.cancel = true">Cancel</button>
    </div>

    <!-- preferred-supplier progress -->
    <div v-if="supplierRun.running || supplierRun.done" class="flex items-center gap-2.5 flex-wrap px-3.5 py-1.5 bg-panel border-b border-line text-xs">
      <span v-if="supplierRun.running" class="inline-block w-3.5 h-3.5 border-2 border-info border-t-transparent rounded-full animate-spin"></span>
      <span v-else class="text-ok">✓</span>
      <span class="text-muted">{{ supplierRun.running ? `Preferring ${supplierRun.supplier}…` : `Preferred ${supplierRun.supplier}` }}</span>
      <div class="flex-1 min-w-[80px] max-w-[280px] h-1.5 bg-[#2d2f34] rounded-full overflow-hidden">
        <div class="h-full bg-info transition-all duration-300" :style="{ width: (100 * supplierRun.done / Math.max(supplierRun.total, 1)) + '%' }"></div>
      </div>
      <span class="font-mono"><b class="text-fg">{{ supplierRun.done }}</b>/{{ supplierRun.total }}</span>
      <span v-if="supplierRun.reorder" class="text-ok">{{ supplierRun.reorder }} reordered</span>
      <span v-if="supplierRun.promote" class="text-info">{{ supplierRun.promote }} swapped</span>
      <span v-if="supplierRun.none" class="text-muted">{{ supplierRun.none }} n/a</span>
      <button v-if="supplierRun.running" class="chip border-err text-err" @click="supplierRun.cancel = true">Cancel</button>
    </div>

    <div v-if="err" class="px-3.5 py-1.5 text-err text-xs bg-[#2a1a1a] border-b border-line">{{ err }}</div>

    <!-- table — collapses to stacked cards on narrow panels (container query, not viewport) -->
    <div class="flex-1 min-h-0 overflow-auto [container-type:inline-size]">
      <table class="bom-table w-full text-xs border-collapse">
        <thead class="sticky top-0 bg-panel text-muted">
          <tr class="text-left">
            <th class="w-6"></th>
            <th class="px-2 py-1.5 font-medium">Value</th>
            <th class="px-2 py-1.5 font-medium">Footprint</th>
            <th class="px-2 py-1.5 font-medium">LCSC / MPN</th>
            <th class="px-2 py-1.5 font-medium text-right">Qty</th>
            <th class="px-2 py-1.5 font-medium">Designators</th>
            <th class="px-2 py-1.5 font-medium text-center">Check</th>
            <th class="px-2 py-1.5 font-medium text-center">Alts</th>
          </tr>
        </thead>
        <tbody>
          <template v-for="r in rows" :key="r.group">
            <tr class="bom-row border-t border-line hover:bg-panel/60 cursor-pointer align-top"
                @click="toggle(r.group)">
              <td class="caret text-muted text-center select-none">{{ expanded[r.group] ? '▾' : '▸' }}</td>
              <td data-label="Value" class="px-2 py-1.5 font-semibold text-fg">
                <span class="card-caret text-muted mr-1">{{ expanded[r.group] ? '▾' : '▸' }}</span>
                {{ r.value || '—' }}
                <span v-if="typeLabel(r)" :title="typeLabel(r)"
                      class="text-muted font-normal ml-1.5 text-[11px] inline-block align-bottom max-w-[52vw] sm:max-w-[320px] truncate">{{ typeLabel(r) }}</span>
                <span v-if="r.orientation_sensitive" title="orientation-sensitive — verify pin 1">🧭</span>
                <span v-if="r.datasheet" title="datasheet + pinout available">📄</span>
                <span v-if="r.risk?.lifecycle" class="badge ml-1"
                      :class="r.risk.level === 'high' ? 'border-err text-err' : 'border-warn text-warn'"
                      :title="'lifecycle status: ' + r.risk.lifecycle">{{ r.risk.lifecycle }}</span>
                <span v-if="r.risk?.single_source" class="badge border-warn text-warn ml-1"
                      title="single-source — only one distributor/LCSC supplies this; add an alternate">1-src</span>
                <span v-if="r.alternates.length" class="badge border-line text-muted ml-1 alt-badge"
                      :title="r.alternates.length + ' approved alternate(s)'">⇄{{ r.alternates.length }}</span>
                <span v-if="r.basic" class="badge border-ok text-ok ml-1" title="JLCPCB Basic part — no assembly setup fee">JLC Basic</span>
                <span v-for="m in r.missing" :key="m" class="badge border-err text-err ml-1">not in {{ m }}</span>
              </td>
              <td data-label="Footprint" class="px-2 py-1.5 text-muted font-mono">{{ r.footprint || '—' }}</td>
              <td data-label="LCSC / MPN" class="px-2 py-1.5 text-muted">
                <span class="pn-full">
                  <span v-if="r.lcsc" class="text-info">{{ r.lcsc }}</span>
                  <span v-if="r.mpn" class="ml-1">{{ r.mpn }}</span>
                  <span v-if="!r.lcsc && !r.mpn" class="text-err">no PN</span>
                </span>
                <!-- compact: a single fab PN (LCSC, or MPN when there's no LCSC#) -->
                <span class="pn-compact font-mono" :class="r.lcsc ? 'text-info' : (r.mpn ? 'text-muted' : 'text-err')">{{ r.lcsc || r.mpn || 'no PN' }}</span>
              </td>
              <td data-label="Qty" class="px-2 py-1.5 text-right text-fg">{{ r.qty }}</td>
              <td data-label="Designators" class="px-2 py-1.5 text-muted font-mono max-w-[240px] truncate">
                {{ r.designators.map((d) => d.ref).join(', ') }}
              </td>
              <td data-label="Check" class="px-2 py-1.5 text-center">
                <button @click.stop="openRow(r.group)" :title="VC[r.value_check].label + ' — open details'"
                        class="inline-flex items-center justify-center min-w-[34px] min-h-[30px] text-lg leading-none rounded hover:bg-panel"
                        :class="VC[r.value_check].cls">
                  {{ VC[r.value_check].sym }}<span v-if="r.sch_pcb_mismatch" class="text-err text-sm" title="schematic and PCB disagree">‼</span>
                </button>
              </td>
              <td data-label="Alts" class="px-2 py-1.5 text-center">
                <button @click.stop="openRow(r.group)"
                        :title="r.alternates.length ? r.alternates.length + ' alternate(s) — open' : 'add an alternate'"
                        class="inline-flex items-center justify-center min-w-[34px] min-h-[30px] text-lg font-bold leading-none rounded hover:bg-panel"
                        :class="r.alternates.length ? 'text-fg' : 'text-info'">
                  {{ r.alternates.length || '+' }}
                </button>
              </td>
            </tr>

            <!-- expanded detail -->
            <tr v-if="expanded[r.group]" :key="r.group + '-x'" class="bom-detail bg-bg border-t border-line">
              <td class="caret"></td>
              <td colspan="7" class="cardfull px-2 py-3">
                <!-- sourcing: chosen MPN + live DigiKey/Mouser enrichment -->
                <div class="mb-4 border border-line rounded-md p-3 bg-panel">
                  <div class="flex items-center gap-2 flex-wrap mb-2">
                    <span class="text-muted uppercase tracking-wider text-[10px]">Sourcing</span>
                    <span class="flex-1"></span>
                    <input v-model="enrichDraft[r.group]" :placeholder="r.lcsc ? `MPN (or Enrich from ${r.lcsc})` : 'MPN to source…'"
                           @keyup.enter="enrich(r)"
                           class="bg-[#2d2f34] border border-line rounded px-2 py-1 text-xs w-[220px]" />
                    <button class="btn" :disabled="enriching[r.group] || (!enrichDraft[r.group] && !r.lcsc)" @click="enrich(r)">
                      <template v-if="enriching[r.group]">
                        <span class="inline-block w-3 h-3 border-2 border-info border-t-transparent rounded-full animate-spin align-[-1px] mr-1"></span>Sourcing…
                      </template>
                      <template v-else>{{ enrichDraft[r.group] ? 'Enrich ⟳' : 'Enrich from LCSC ⟳' }}</template>
                    </button>
                  </div>
                  <div v-if="enrichFlash[r.group]" class="text-[11px] mb-2 flex items-center gap-1"
                       :class="enrichFlash[r.group].ok ? 'text-ok' : 'text-err'">
                    <span>{{ enrichFlash[r.group].ok ? '✓' : '✗' }}</span>
                    <span>{{ enrichFlash[r.group].msg }}</span>
                  </div>
                  <template v-if="r.sourcing?.mpn">
                   <div class="flex gap-3 items-start">
                    <!-- part photo: a left-column anchor (hides itself when the part has none) -->
                    <img :src="partImg(r)" loading="lazy" @error="hideImg" alt="" title="click to enlarge"
                         @click="lightbox = partImg(r)"
                         class="w-20 h-20 shrink-0 object-contain bg-white rounded border border-line cursor-zoom-in" />
                    <div class="min-w-0 flex-1">
                    <div class="flex gap-x-4 gap-y-1 flex-wrap text-[11px] items-center">
                      <span class="font-mono font-bold text-fg">{{ r.sourcing.mpn }}</span>
                      <span class="text-muted">{{ r.sourcing.manufacturer }}</span>
                      <span v-if="r.sourcing.package_size">📦 {{ r.sourcing.package_size }}</span>
                      <span v-if="r.sourcing.lifecycle_status" :class="LIFE[r.sourcing.lifecycle_status] || 'text-muted'">
                        {{ r.sourcing.lifecycle_status }}</span>
                      <a v-if="r.sourcing.datasheet_url" :href="r.sourcing.datasheet_url" target="_blank"
                         class="text-info">datasheet ↗</a>
                    </div>
                    <div v-if="r.sourcing.description" class="text-[11px] text-fg mt-1">{{ r.sourcing.description }}</div>
                    <div class="flex gap-x-3 flex-wrap text-[10px] text-muted mt-1">
                      <span v-if="r.sourcing.rohs">RoHS {{ r.sourcing.rohs }}</span>
                      <span v-if="r.sourcing.reach">REACH {{ r.sourcing.reach }}</span>
                      <span v-if="r.sourcing.msl">MSL {{ r.sourcing.msl }}</span>
                      <span v-if="r.sourcing.eccn">ECCN {{ r.sourcing.eccn }}</span>
                      <span v-if="r.sourcing.hts_code">HTS {{ r.sourcing.hts_code }}</span>
                      <span v-if="r.sourcing.country_of_origin">COO {{ r.sourcing.country_of_origin }}</span>
                      <span v-if="r.sourcing.enriched_at">· enriched {{ r.sourcing.enriched_at.slice(0, 10) }}</span>
                    </div>
                    <div class="overflow-x-auto">
                      <table class="mt-2 text-[11px]">
                        <tr v-for="o in (liveData[r.group]?.offers || fallbackOffers(r))" :key="o.distributor"
                            class="border-t border-line">
                          <td class="py-0.5 pr-3">
                            <a v-if="distUrl(o)" :href="distUrl(o)" target="_blank" rel="noopener"
                               class="chip border-info text-info hover:bg-[#1e2a38] inline-flex items-center gap-1"
                               :title="`open ${o.distributor} product page`">{{ o.distributor }}<span class="text-[9px] opacity-80">↗</span></a>
                            <span v-else class="chip border-info text-info">{{ o.distributor }}</span>
                            <span v-if="o.distributor === r.sourcing?.preferred_supplier" class="badge border-ok text-ok ml-1" title="preferred supplier — cost & cart use this">★</span>
                          </td>
                          <td class="py-0.5 pr-3 font-mono">{{ o.dpn || '—' }}</td>
                          <td class="py-0.5 pr-3 text-muted whitespace-nowrap">stock {{ stockFmt(o.stock) }}</td>
                          <td class="py-0.5 pr-3 whitespace-nowrap">@1 {{ money(o.price_1) }}</td>
                          <td class="py-0.5 pr-3 whitespace-nowrap">@100 {{ money(o.price_100) }}</td>
                        </tr>
                      </table>
                    </div>
                    <div v-if="r.cost?.unit_1 != null" class="text-[11px] mt-1.5">
                      line: <b class="text-fg">{{ money(r.cost.ext_1 * nBoards) }}</b> @1 ·
                      <b class="text-fg">{{ money(r.cost.ext_100 * nBoards) }}</b> @100
                      <span class="text-muted">({{ r.qty }}<span v-if="nBoards > 1">×{{ nBoards }}</span>
                        × {{ money(r.cost.unit_1) }} via {{ r.cost.distributor || '—' }})</span>
                    </div>
                    <div class="text-[10px] text-muted mt-1.5">
                      fab: <span v-if="r.lcsc" class="text-info">LCSC {{ r.lcsc }}</span>
                      <span v-else class="text-warn">no LCSC — needed for JLC assembly</span>
                      <span v-if="!liveData[r.group]" class="ml-1">· click Enrich for live stock/price</span>
                    </div>
                    </div><!-- /info column -->
                   </div><!-- /image + info row -->
                  </template>
                  <div v-else class="text-muted text-[11px]">
                    Not sourced yet —
                    <template v-if="r.lcsc">Enrich to resolve the MPN from <span class="text-info">{{ r.lcsc }}</span> and pull live DigiKey/Mouser + LCSC data.</template>
                    <template v-else>enter the MPN and Enrich to pull live DigiKey/Mouser data.</template>
                  </div>
                </div>

                <!-- datasheet & pinout (merged in from the old Parts tab) -->
                <div v-if="r.datasheet" class="mb-4 border border-line rounded-md p-3 bg-panel">
                  <div class="flex items-center gap-2 flex-wrap mb-2">
                    <span class="text-muted uppercase tracking-wider text-[10px]">Datasheet &amp; pinout</span>
                    <span class="text-muted text-[11px] break-all">{{ r.datasheet.pdf }}<span v-if="r.datasheet.page_count"> · {{ r.datasheet.page_count }}p</span></span>
                    <span class="flex-1"></span>
                    <button class="chip border-info text-[#cfe0e5]" @click="openDS(r.datasheet, pinoutPage(r.datasheet))">Datasheet ↗</button>
                    <button class="chip" @click="togglePins(r.datasheet)">Pins ▾</button>
                    <template v-for="(label, k) in SECLABEL" :key="k">
                      <button v-if="r.datasheet.sections?.[k]" class="chip" @click="openDS(r.datasheet, r.datasheet.sections[k])">{{ label }}</button>
                    </template>
                  </div>
                  <div class="flex gap-1.5 flex-wrap">
                    <template v-if="r.datasheet.pinouts?.length">
                      <div v-for="f in r.datasheet.pinouts" :key="f.path">
                        <img :src="figUrl(r.datasheet.slug, f.path)" loading="lazy"
                             @click="lightbox = figUrl(r.datasheet.slug, f.path)"
                             class="w-[84px] h-16 object-contain p-0.5 bg-[#11141a] border border-line rounded cursor-pointer hover:border-info" />
                        <div class="text-[10px] text-muted text-center w-[84px] -mt-1">{{ f.package || ('p' + f.page) }}</div>
                      </div>
                    </template>
                    <div v-else-if="r.datasheet.sections?.pinout && r.datasheet.dsidx != null">
                      <img :src="pageThumb(r.datasheet)" loading="lazy" @click="lightbox = pageThumb(r.datasheet)"
                           class="w-[84px] h-16 object-contain p-0.5 bg-[#11141a] border border-line rounded cursor-pointer hover:border-info" />
                      <div class="text-[10px] text-muted text-center w-[84px] -mt-1">Pinout p{{ r.datasheet.sections.pinout }}</div>
                    </div>
                  </div>
                  <div v-if="pins[r.datasheet.slug]" class="mt-2 border-t border-dashed border-line pt-1.5 text-xs">
                    <span v-if="pins[r.datasheet.slug].loading">extracting…</span>
                    <span v-else-if="pins[r.datasheet.slug].error" class="text-warn">extraction failed</span>
                    <template v-else>
                      <span class="uppercase text-[11px]" :class="confColor[pins[r.datasheet.slug].data.confidence]">
                        pin draft · {{ pins[r.datasheet.slug].data.confidence }}
                        <span v-if="pins[r.datasheet.slug].data.package"> · {{ pins[r.datasheet.slug].data.package }}</span>
                      </span>
                      <div class="overflow-x-auto">
                        <table class="my-1"><tbody>
                          <tr v-for="(pp, i) in pins[r.datasheet.slug].data.pins" :key="i">
                            <td class="text-info text-right pr-2">{{ pp.number }}</td>
                            <td class="pr-2">{{ pp.name }}</td>
                            <td class="text-muted">{{ pp.etype }}</td>
                          </tr>
                        </tbody></table>
                      </div>
                      <div v-for="(w, i) in pins[r.datasheet.slug].data.warnings" :key="i" class="text-warn text-[11px]">! {{ w }}</div>
                    </template>
                  </div>
                </div>
                <div v-else class="mb-4 text-muted text-[11px] border border-dashed border-line rounded-md p-2">
                  No local datasheet
                  <DatasheetImportInline :bid="bid" :name="r.sourcing?.mpn || r.mpn || r.value || 'datasheet'"
                                         compact @imported="importedDatasheet" />
                </div>

                <div class="bom-2col grid gap-4" style="grid-template-columns: 1fr 1fr">
                  <!-- per-designator value-check + orientation -->
                  <div>
                    <div class="text-muted uppercase tracking-wider text-[10px] mb-1.5">
                      Per-designator · value check & placed orientation
                    </div>
                    <div class="flex flex-col gap-2">
                      <div v-for="d in r.designators" :key="d.ref"
                           class="flex gap-3 items-center border border-line rounded-md p-2 bg-panel">
                        <img v-if="d.placed" :src="orientUrl(d.ref)" loading="lazy"
                             class="w-[90px] h-[90px] shrink-0 rounded bg-[#0d0f14] border border-line" />
                        <div v-else class="w-[90px] h-[90px] shrink-0 rounded bg-[#0d0f14] border border-line
                                    flex items-center justify-center text-muted text-[10px] text-center">not on PCB</div>
                        <div class="min-w-0">
                          <div class="font-mono font-bold text-fg">
                            {{ d.ref }}
                            <span v-if="d.orientation_sensitive" class="badge border-warn text-warn ml-1">verify pin 1</span>
                          </div>
                          <div v-if="d.placed" class="text-muted text-[11px]">{{ d.side }} · {{ d.rot }}°</div>
                          <table class="mt-1 text-[11px]">
                            <tr><td class="text-muted pr-2">sch</td><td class="font-mono">{{ d.value_check.sch || '—' }}</td></tr>
                            <tr><td class="text-muted pr-2">pcb</td><td class="font-mono">{{ d.value_check.pcb || '—' }}</td></tr>
                            <tr><td class="text-muted pr-2">bom</td><td class="font-mono">{{ d.value_check.bom || '—' }}</td></tr>
                          </table>
                          <div :class="VC[d.value_check.level].cls" class="text-[11px] mt-0.5">
                            {{ VC[d.value_check.level].sym }} {{ VC[d.value_check.level].label }}
                            <span v-if="d.value_check.sch_pcb_mismatch" class="text-err">· sch↔pcb disagree</span>
                          </div>
                        </div>
                      </div>
                    </div>
                  </div>

                  <!-- alternates -->
                  <div>
                    <div class="flex items-center gap-2 mb-1.5">
                      <span class="text-muted uppercase tracking-wider text-[10px]">Approved alternates</span>
                      <span class="flex-1"></span>
                      <button v-if="r.alternates.length && (r.sourcing?.mpn || r.lcsc)"
                              class="chip border-info text-info inline-flex items-center gap-1" :disabled="compare[r.group]?.running"
                              @click="compareAll(r)">
                        <span v-if="compare[r.group]?.running" class="inline-block w-3 h-3 border-2 border-info border-t-transparent rounded-full animate-spin"></span>
                        {{ compare[r.group]?.running ? `comparing ${compare[r.group].done}/${compare[r.group].total}…` : 'Compare stock & price ⚖' }}
                      </button>
                    </div>
                    <div v-if="libAlts(r).length" class="mb-2">
                      <div class="text-[10px] text-muted mb-1">From approved_parts.csv (library)</div>
                      <div v-for="a in libAlts(r)" :key="a.mpn" class="flex gap-2 items-center text-[11px] py-0.5">
                        <span class="badge border-line text-muted">lib</span>
                        <span class="font-mono text-fg">{{ a.mpn }}</span>
                        <span class="text-muted truncate flex-1">{{ a.reason }}</span>
                        <button class="chip border-info text-info !py-0 !px-1.5" :disabled="busy"
                                title="make this the primary part (current primary → alternate)" @click="promote(r, a.mpn, a.lcsc)">↑ primary</button>
                      </div>
                    </div>
                    <div v-for="a in userAlts(r)" :key="a.mpn" class="flex gap-2 items-center text-[11px] py-0.5">
                      <span class="badge border-ok text-ok">alt</span>
                      <span class="font-mono text-fg">{{ a.mpn }}</span>
                      <span v-if="a.lcsc" class="text-info">{{ a.lcsc }}</span>
                      <span class="text-muted truncate flex-1">{{ a.reason }}</span>
                      <button class="chip border-info text-info !py-0 !px-1.5" :disabled="busy"
                              title="make this the primary part (current primary → alternate)" @click="promote(r, a.mpn, a.lcsc)">↑ primary</button>
                      <button class="text-muted hover:text-err px-1" title="remove" @click="removeAlt(r, a.mpn)">✕</button>
                    </div>
                    <div v-if="!libAlts(r).length && !userAlts(r).length" class="text-muted text-[11px] mb-2">
                      No alternates yet — add one so the fab can substitute instead of leaving this unpopulated.
                    </div>
                    <form class="flex gap-1.5 mt-2 flex-wrap" @submit.prevent="addAlt(r)">
                      <input v-model="draft[r.group].mpn" placeholder="MPN"
                             class="bg-[#2d2f34] border border-line rounded px-2 py-1 w-[130px]" />
                      <input v-model="draft[r.group].lcsc" placeholder="LCSC (opt)"
                             class="bg-[#2d2f34] border border-line rounded px-2 py-1 w-[90px]" />
                      <input v-model="draft[r.group].reason" placeholder="reason (opt)"
                             class="bg-[#2d2f34] border border-line rounded px-2 py-1 flex-1 min-w-[100px]" />
                      <button class="btn" type="submit" :disabled="busy">Add alt</button>
                    </form>

                    <!-- find alternates: shared PartSearch, auto-prefilled from the part's specs -->
                    <button class="chip border-info text-info mt-2 inline-flex items-center gap-1" @click="toggleFind(r)">
                      🔍 {{ findOpen[r.group] ? 'Hide search' : 'Find alternates' }}
                    </button>
                    <div v-show="findOpen[r.group]" class="mt-2">
                      <PartSearch :bid="bid" :match-mpn="r.sourcing?.mpn || ''" :initial-query="findQuery(r)"
                                  :value="r.value" :kind="valueKind(r)"
                                  addable :added-mpns="userAlts(r).map((a) => a.mpn)"
                                  @add="onAddAlt(r, $event)" />
                    </div>
                  </div>
                </div>

                <!-- full-width live comparison: primary vs each alternate across distributors -->
                <div v-if="compare[r.group]?.rows.length" class="mt-4 border border-line rounded-md p-3 bg-panel">
                  <div class="text-muted uppercase tracking-wider text-[10px] mb-2">
                    Live comparison — stock · unit price @1 (prototype: DigiKey/Mouser · fab: LCSC)
                  </div>
                  <div class="overflow-x-auto">
                    <table class="text-[11px] w-full">
                      <thead class="text-muted text-left">
                        <tr>
                          <th class="py-1 pr-3 font-medium">Part</th>
                          <th class="py-1 pr-3 font-medium">Lifecycle</th>
                          <th v-for="d in CMP_DISTS" :key="d" class="py-1 pr-3 font-medium">{{ d }}</th>
                          <th></th>
                        </tr>
                      </thead>
                      <tbody>
                        <tr v-for="row in compare[r.group].rows" :key="row.mpn + row.kind" class="border-t border-line">
                          <td class="py-1 pr-3">
                            <span class="font-mono text-fg">{{ row.mpn }}</span>
                            <span v-if="row.kind === 'primary'" class="badge border-info text-info ml-1">primary</span>
                            <a v-if="row.ds" :href="row.ds" target="_blank" class="text-info ml-1">↗</a>
                          </td>
                          <td class="py-1 pr-3" :class="LIFE[row.lifecycle] || 'text-muted'">
                            {{ row.notFound ? 'not found' : (row.lifecycle || '—') }}
                          </td>
                          <td v-for="d in CMP_DISTS" :key="d" class="py-1 pr-3 whitespace-nowrap">
                            <component v-if="offerFor(row, d)" :is="distUrl(offerFor(row, d)) ? 'a' : 'span'"
                                       :href="distUrl(offerFor(row, d)) || null" :target="distUrl(offerFor(row, d)) ? '_blank' : null"
                                       rel="noopener" :class="distUrl(offerFor(row, d)) ? 'hover:underline' : ''"
                                       :title="distUrl(offerFor(row, d)) ? `open ${d} product page` : null">
                              <span :class="offerFor(row, d).stock ? 'text-fg' : 'text-err'">{{ stockFmt(offerFor(row, d).stock) }}</span>
                              <span class="text-muted"> · {{ money(offerFor(row, d).price_1) }}</span>
                            </component>
                            <span v-else class="text-muted">—</span>
                          </td>
                          <td class="py-1">
                            <button v-if="row.kind === 'alt' && !row.notFound" class="chip border-ok text-ok"
                                    :disabled="busy" @click="promoteRow(r, row.mpn)" title="make this the primary part (current primary → alternate)">use</button>
                          </td>
                        </tr>
                      </tbody>
                    </table>
                  </div>
                </div>
              </td>
            </tr>
          </template>
          <tr v-if="!rows.length"><td colspan="8" class="text-muted text-center p-8">no BOM lines match</td></tr>
        </tbody>
      </table>
    </div>

    <!-- datasheet-figure lightbox -->
    <div v-if="lightbox" class="fixed inset-0 z-50 bg-black/80 flex items-center justify-center p-5" @click="lightbox = null">
      <img :src="lightbox" class="max-w-[96vw] max-h-[92vh] rounded-md bg-white" />
    </div>

    <!-- work-through unsourced queue -->
    <div v-if="queue.open" class="fixed inset-0 z-50 bg-black/60 flex items-start justify-center p-2 sm:p-6 overflow-auto">
      <div class="bg-bg border border-line rounded-xl w-full max-w-3xl my-2 sm:my-4">
        <div class="flex items-center gap-2 px-4 py-2.5 border-b border-line bg-head rounded-t-xl sticky top-0">
          <span class="font-bold text-fg">Source unsourced</span>
          <span class="text-muted text-xs font-mono">{{ queue.i + 1 }} / {{ queue.groups.length }}</span>
          <span class="flex-1"></span>
          <span class="text-muted text-xs">{{ unsourced.length }} left</span>
          <button class="btn !py-1" @click="queue.open = false">Done ✕</button>
        </div>
        <template v-if="queueRow">
          <!-- the line being sourced -->
          <div class="px-4 py-3 border-b border-line flex items-baseline gap-x-3 gap-y-1 flex-wrap">
            <span class="text-lg font-bold text-fg">{{ queueRow.value || '—' }}</span>
            <span v-if="queueRow.type" class="text-muted text-xs">{{ queueRow.type }}</span>
            <span class="font-mono text-muted text-xs">{{ queueRow.footprint }}</span>
            <span class="text-muted text-xs">×{{ queueRow.qty }} · {{ queueRow.designators.map((d) => d.ref).join(', ') }}</span>
          </div>
          <!-- JLC Basic recommendation -->
          <div class="px-4 py-3 border-b border-line">
            <div class="text-muted uppercase tracking-wider text-[10px] mb-1.5">Recommended · JLCPCB Basic</div>
            <div v-if="queue.basicBusy" class="text-muted text-xs inline-flex items-center gap-1.5">
              <span class="inline-block w-3 h-3 border-2 border-info border-t-transparent rounded-full animate-spin"></span>checking the Basic list…
            </div>
            <div v-else-if="queue.basic" class="flex items-center gap-x-3 gap-y-1 flex-wrap border border-ok rounded-md p-2.5 bg-panel">
              <span class="badge border-ok text-ok">JLC Basic</span>
              <span class="font-mono font-bold text-fg">{{ queue.basic.mpn }}</span>
              <span class="text-info text-xs">{{ queue.basic.lcsc }}</span>
              <span class="text-muted text-xs">{{ queue.basic.value }} · {{ queue.basic.package }} · ${{ queue.basic.price }}</span>
              <span class="flex-1"></span>
              <button class="btn btn-primary" :disabled="queue.busy" @click="assignPrimary(queue.basic.mpn, queue.basic.lcsc)">✓ Use this</button>
            </div>
            <div v-else class="text-muted text-xs">No JLC Basic match for this value/package — pick one from the search below.</div>
            <div v-if="queue.basic && valueKind(queueRow) === 'capacitor'" class="text-[10px] text-warn mt-1">
              matched by capacitance + package — glance at the rated voltage before assembly
            </div>
          </div>
          <!-- other candidates: parametric DigiKey/Mouser search -->
          <div class="px-4 py-3">
            <div class="text-muted uppercase tracking-wider text-[10px] mb-1.5">Or search DigiKey / Mouser</div>
            <PartSearch :key="queueRow.group" :bid="bid" :value="queueRow.value" :kind="valueKind(queueRow)"
                        :initial-query="findQuery(queueRow)" addable add-label="Use" :added-mpns="[]"
                        @add="assignPrimary($event.mpn, '')" />
          </div>
          <div class="flex items-center gap-2 px-4 py-2.5 border-t border-line">
            <button class="btn" :disabled="queue.busy" @click="queueNext">Skip →</button>
          </div>
        </template>
        <div v-else class="p-8 text-center text-muted">Nothing left to source. <button class="btn ml-2" @click="queue.open = false">Close</button></div>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* Compact-only bits: the inline ▸ caret, the alternates-count badge, and the single-PN
   swap are hidden in the wide table and revealed inside the container query below. */
.card-caret,
.alt-badge,
.pn-compact { display: none; }

/* Below ~800px of PANEL width (not viewport — so a split/half-width desktop also gets
   cards), the BOM table restyles into a compact card per line: 3 tight rows on a
   1fr/auto/auto grid — identity on the left, status·qty·PN aligned on the right — so
   several parts fit on a phone screen. Child combinators keep this off the nested tables. */
@container (max-width: 800px) {
  .bom-table,
  .bom-table > tbody,
  .bom-table > tbody > tr,
  .bom-table > tbody > tr > td { display: block; width: auto; }
  .bom-table > thead { display: none; }
  .bom-table > tbody > tr > td.caret { display: none; }
  .card-caret { display: inline; }
  .alt-badge { display: inline-flex; }
  .pn-full { display: none; }              /* verbose LCSC+MPN → one fab PN in the corner */
  .pn-compact { display: inline; }

  .bom-table > tbody > tr.bom-row {
    display: grid; grid-template-columns: 1fr auto auto; gap: 1px 8px; align-items: baseline;
    border: 1px solid #34363b; border-radius: 8px; margin: 6px; padding: 7px 10px;
    font-size: 12.5px;
  }
  .bom-table > tbody > tr.bom-row > td {
    border: 0; padding: 1px 0; text-align: left;
    white-space: normal; max-width: none; overflow: visible;
  }
  /* Drop the per-cell labels in compact mode — position + colour carry the meaning. */
  .bom-table > tbody > tr.bom-row > td[data-label]::before { content: ""; }
  /* Row 1: value (+ badges) · check · ×qty.  Row 2: designators.  Row 3: footprint · PN. */
  .bom-table > tbody > tr.bom-row > td[data-label="Value"]       { grid-column: 1; grid-row: 1; font-weight: 700; font-size: 14px; }
  .bom-table > tbody > tr.bom-row > td[data-label="Check"]       { grid-column: 2; grid-row: 1; text-align: right; }
  .bom-table > tbody > tr.bom-row > td[data-label="Qty"]         { grid-column: 3; grid-row: 1; text-align: right; }
  .bom-table > tbody > tr.bom-row > td[data-label="Qty"]::before { content: "×"; color: #8a8f98; }
  .bom-table > tbody > tr.bom-row > td[data-label="Designators"] { grid-column: 1 / -1; grid-row: 2; color: #8a8f98; font-size: 11.5px; }
  .bom-table > tbody > tr.bom-row > td[data-label="Footprint"]   { grid-column: 1 / 3; grid-row: 3; color: #8a8f98; }
  .bom-table > tbody > tr.bom-row > td[data-label="LCSC / MPN"]  { grid-column: 3; grid-row: 3; text-align: right; white-space: nowrap; max-width: 42vw; overflow: hidden; text-overflow: ellipsis; }
  .bom-table > tbody > tr.bom-row > td[data-label="Alts"]        { display: none; }   /* → ⇄N badge on the value row */

  .bom-table > tbody > tr.bom-detail { margin: -2px 6px 10px; }
  .bom-table > tbody > tr.bom-detail > td.cardfull { padding: 4px 0 0; }

  .bom-2col { grid-template-columns: 1fr !important; }
}
</style>
