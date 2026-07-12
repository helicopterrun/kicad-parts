<script setup>
import { ref, reactive, computed, watch, onMounted, inject } from 'vue'
import { getJSON, sendJSON, boardUrl } from '../../api'
import { useLive } from '../../stores/live'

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

const data = ref(null)
const err = ref('')
const q = ref('')
const filter = ref('all')            // all | mismatch | orient | needalts
const expanded = reactive({})        // group -> bool
const draft = reactive({})           // group -> { mpn, lcsc, reason }
const enrichDraft = reactive({})     // group -> mpn being enriched
const liveData = reactive({})        // group -> { live, offers } from the last enrich (ephemeral)
const busy = ref(false)
const enriching = reactive({})       // group -> bool: per-line enrich spinner
const enrichFlash = reactive({})     // group -> { ok, msg }: transient per-line status
const bulk = reactive({ running: false, done: 0, total: 0, notFound: 0, failed: 0, cancel: false, current: '' })

function flashEnrich(g, ok, msg) {
  enrichFlash[g] = { ok, msg }
  setTimeout(() => { if (enrichFlash[g]?.msg === msg) delete enrichFlash[g] }, ok ? 5000 : 8000)
}

async function load() {
  if (!props.bid) return
  try { data.value = await getJSON(boardUrl(props.bid, 'bom')); err.value = '' }
  catch (e) { err.value = String(e); data.value = { rows: [], summary: {} } }
}
onMounted(load)
watch(() => props.bid, load)
watch(() => live.pcbMtime, load)
watch(() => live.schMtime, load)
watch(() => live.partsEpoch, load)   // datasheet ingest/fetch → refresh the datasheet facet

const sum = computed(() => data.value?.summary || {})
const rows = computed(() => {
  const s = q.value.trim().toLowerCase()
  return (data.value?.rows || []).filter((r) => {
    if (filter.value === 'mismatch' && r.value_check !== 'mismatch') return false
    if (filter.value === 'orient' && !r.orientation_sensitive) return false
    if (filter.value === 'needalts' && r.alternates.length) return false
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
    data.value = { rows: resp.rows, summary: resp.summary }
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
      data.value = { rows: resp.rows, summary: resp.summary }
      const res = resp.result
      if (res?.found) { if (res.live) liveData[r.group] = { live: res.live, offers: res.offers } }
      else bulk.notFound++
    } catch (e) { bulk.failed++ }
    bulk.done++
  }
  bulk.current = ''
  bulk.running = false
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
function fallbackOffers(r) {
  const s = r.sourcing || {}
  const out = []
  if (s.preferred_distributor)
    out.push({ distributor: s.preferred_distributor, dpn: s.preferred_dpn, url: s.distributor_url })
  if (s.distributor_2)
    out.push({ distributor: s.distributor_2, dpn: s.dpn_2, url: s.distributor_2_url })
  if (s.lcsc || r.lcsc)
    out.push({ distributor: 'LCSC', dpn: s.lcsc || r.lcsc, url: s.lcsc_url })
  return out
}
const userAlts = (r) => r.alternates.filter((a) => a.source === 'user')
const libAlts = (r) => r.alternates.filter((a) => a.source === 'approved')
function orientUrl(ref) { return boardUrl(props.bid, `part/orient.svg?ref=${encodeURIComponent(ref)}`) }
// Product photo for the chosen MPN (cached locally on first view; LCSC# as fallback).
function partImg(r) {
  const mpn = r.sourcing?.mpn || r.mpn || ''
  return boardUrl(props.bid, `part/image?mpn=${encodeURIComponent(mpn)}&lcsc=${encodeURIComponent(r.lcsc || '')}`)
}
const hideImg = (e) => { e.target.style.display = 'none' }

// ── alternates editing (persists to .cockpit/bom_alternates.json) ──
async function saveAlts(r, list) {
  busy.value = true
  try { data.value = await sendJSON(boardUrl(props.bid, 'bom/alternates'), 'PUT', { group: r.group, alternates: list }) }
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

// ── find alternates: faceted DigiKey search for candidate parts (instead of typing an MPN) ──
const find = reactive({})     // group -> { open, q, running, results:{candidates,facets}, error, filters, category_id }
function findFor(g) {
  if (!find[g]) find[g] = { open: false, q: '', running: false, results: null, error: '', filters: [], category_id: null }
  return find[g]
}
function toggleFind(r) {
  const f = findFor(r.group)
  f.open = !f.open
  if (f.open && !f.q) f.q = [r.value, r.sourcing?.package_size].filter(Boolean).join(' ').trim()
}
async function runFind(r, allowAuto = false) {
  const f = findFor(r.group)
  const q = (f.q || '').trim()
  if (!q) return
  const wantAuto = allowAuto && !f.filters.length   // auto-prefill only the initial search
  f.running = true; f.error = ''
  try {
    const res = await sendJSON(boardUrl(props.bid, 'bom/search'), 'POST',
      { q, limit: 15, category_id: f.category_id, filters: f.filters,
        match_mpn: wantAuto ? (r.sourcing?.mpn || '') : '' })
    f.results = res
    if (wantAuto && res.applied?.length) {          // reflect the auto-applied specs as chips
      f.filters = res.applied.map((a) => ({ parameter_id: a.parameter_id, value_id: a.value_id, label: a.label }))
      f.category_id = res.applied[0].category_id
    }
  } catch (e) { f.error = String(e) } finally { f.running = false }
}
// Toggle a parametric refine (e.g. Capacitance = "10 µF") and re-search on-spec.
function toggleFacet(r, facet, val) {
  const f = findFor(r.group)
  const i = f.filters.findIndex((x) => x.parameter_id === facet.parameter_id && x.value_id === val.id)
  if (i >= 0) f.filters.splice(i, 1)
  else { f.filters.push({ parameter_id: facet.parameter_id, value_id: val.id, label: `${facet.name}: ${val.name}` }); f.category_id = facet.category_id }
  if (!f.filters.length) f.category_id = null
  runFind(r)
}
const facetActive = (r, pid, vid) => findFor(r.group).filters.some((x) => x.parameter_id === pid && x.value_id === vid)
function clearFacets(r) { const f = findFor(r.group); f.filters = []; f.category_id = null; runFind(r) }
function addFound(r, c) {
  if (userAlts(r).some((a) => a.mpn === c.mpn)) return
  saveAlts(r, [...userAlts(r).map(({ mpn, lcsc, reason }) => ({ mpn, lcsc, reason })),
              { mpn: c.mpn, lcsc: '', reason: `${c.manufacturer} · ${c.package}`.trim() }])
}
const isAdded = (r, mpn) => userAlts(r).some((a) => a.mpn === mpn)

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
async function useAlternate(r, mpn) {        // promote an alternate to the chosen (committed) part
  busy.value = true; err.value = ''
  try {
    const resp = await sendJSON(boardUrl(props.bid, 'bom/enrich'), 'POST', { group: r.group, mpn })
    data.value = { rows: resp.rows, summary: resp.summary }
    if (resp.result?.found) { liveData[r.group] = { live: resp.result.live, offers: resp.result.offers }; enrichDraft[r.group] = mpn }
  } catch (e) { err.value = String(e) } finally { busy.value = false }
}
</script>

<template>
  <div class="h-full flex flex-col">
    <!-- header: summary + filters + export -->
    <div class="flex items-center gap-2 sm:gap-3 flex-wrap px-2.5 py-1.5 sm:px-3.5 sm:py-2 bg-head border-b border-line text-xs">
      <span class="text-muted uppercase tracking-wider">BOM</span>
      <span><b class="text-fg">{{ sum.parts || 0 }}</b> parts · <b class="text-fg">{{ sum.lines || 0 }}</b> lines</span>
      <span :class="sum.value_mismatches ? 'text-err' : 'text-muted'">
        <b>{{ sum.value_mismatches || 0 }}</b> value mismatch<span v-if="sum.sch_pcb_mismatches">
          (<b>{{ sum.sch_pcb_mismatches }}</b> sch↔pcb)</span>
      </span>
      <span class="text-muted"><b class="text-warn">{{ sum.orientation_sensitive || 0 }}</b> orient-sensitive</span>
      <span class="text-muted"><b :class="sum.unsourced_lines ? 'text-info' : 'text-ok'">{{ sum.sourced_lines || 0 }}</b>/{{ sum.lines || 0 }} sourced</span>
      <span class="text-muted"><b :class="sum.without_datasheet ? 'text-warn' : 'text-ok'">{{ sum.with_datasheet || 0 }}</b>/{{ sum.lines || 0 }} datasheet</span>
      <span class="flex-1"></span>
      <div class="flex gap-1 flex-wrap">
        <button v-for="f in ['all', 'mismatch', 'orient', 'needalts', 'nosrc', 'nods']" :key="f" @click="filter = f"
                class="chip" :class="filter === f ? 'border-info text-fg' : 'text-muted'">
          {{ { all: 'All', mismatch: 'Mismatches', orient: 'Orient', needalts: 'Need alts', nosrc: 'Unsourced', nods: 'No datasheet' }[f] }}
        </button>
      </div>
      <input v-model="q" type="search" placeholder="filter…"
             class="bg-[#2d2f34] border border-line rounded-md px-2.5 py-1.5 w-[140px]" />
      <button v-if="!bulk.running && unsourcedWithLcsc.length" class="btn" @click="enrichAll"
              :title="`resolve MPN + pull DigiKey/Mouser/LCSC for ${unsourcedWithLcsc.length} unsourced lines`">
        Enrich all from LCSC ⟳ <span class="text-muted">({{ unsourcedWithLcsc.length }})</span>
      </button>
      <a :href="boardUrl(bid, 'bom.csv')" class="btn" download>Download fab BOM ↓</a>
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
                <span v-if="r.orientation_sensitive" title="orientation-sensitive — verify pin 1">🧭</span>
                <span v-if="r.datasheet" title="datasheet + pinout available">📄</span>
                <span v-for="m in r.missing" :key="m" class="chip border-err text-err ml-1">not in {{ m }}</span>
              </td>
              <td data-label="Footprint" class="px-2 py-1.5 text-muted font-mono">{{ r.footprint || '—' }}</td>
              <td data-label="LCSC / MPN" class="px-2 py-1.5 text-muted">
                <span v-if="r.lcsc" class="text-info">{{ r.lcsc }}</span>
                <span v-if="r.mpn" class="ml-1">{{ r.mpn }}</span>
                <span v-if="!r.lcsc && !r.mpn" class="text-err">no PN</span>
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
                    <div class="flex gap-x-4 gap-y-1 flex-wrap text-[11px] items-center">
                      <img :src="partImg(r)" loading="lazy" @error="hideImg" alt=""
                           class="w-10 h-10 shrink-0 object-contain bg-white rounded border border-line" />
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
                          </td>
                          <td class="py-0.5 pr-3 font-mono">{{ o.dpn || '—' }}</td>
                          <td class="py-0.5 pr-3 text-muted whitespace-nowrap">stock {{ stockFmt(o.stock) }}</td>
                          <td class="py-0.5 pr-3 whitespace-nowrap">@1 {{ money(o.price_1) }}</td>
                          <td class="py-0.5 pr-3 whitespace-nowrap">@100 {{ money(o.price_100) }}</td>
                        </tr>
                      </table>
                    </div>
                    <div class="text-[10px] text-muted mt-1.5">
                      fab: <span v-if="r.lcsc" class="text-info">LCSC {{ r.lcsc }}</span>
                      <span v-else class="text-warn">no LCSC — needed for JLC assembly</span>
                      <span v-if="!liveData[r.group]" class="ml-1">· click Enrich for live stock/price</span>
                    </div>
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
                  No local datasheet ·
                  <code class="bg-[#11141a] px-1 rounded text-[#cfe0e5]">kb datasheet fetch {{ r.sourcing?.mpn || r.mpn || r.value }}</code>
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
                            <span v-if="d.orientation_sensitive" class="chip border-warn text-warn ml-1">verify pin 1</span>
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
                        <span class="chip border-line text-muted">lib</span>
                        <span class="font-mono text-fg">{{ a.mpn }}</span>
                        <span class="text-muted truncate">{{ a.reason }}</span>
                      </div>
                    </div>
                    <div v-for="a in userAlts(r)" :key="a.mpn" class="flex gap-2 items-center text-[11px] py-0.5">
                      <span class="chip border-ok text-ok">alt</span>
                      <span class="font-mono text-fg">{{ a.mpn }}</span>
                      <span v-if="a.lcsc" class="text-info">{{ a.lcsc }}</span>
                      <span class="text-muted truncate flex-1">{{ a.reason }}</span>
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

                    <!-- find alternates via DigiKey keyword search (instead of typing an MPN) -->
                    <button class="chip border-info text-info mt-2 inline-flex items-center gap-1" @click="toggleFind(r)">
                      🔍 {{ findFor(r.group).open ? 'Hide search' : 'Find alternates' }}
                    </button>
                    <div v-if="findFor(r.group).open" class="mt-2 border border-line rounded-md p-2 bg-[#17181b]">
                      <form class="flex gap-1.5 flex-wrap items-center" @submit.prevent="runFind(r, true)">
                        <input v-model="find[r.group].q" placeholder="e.g. 10uF 0402 X7R 16V"
                               class="bg-[#2d2f34] border border-line rounded px-2 py-1 flex-1 min-w-[160px]" />
                        <button class="btn" type="submit" :disabled="findFor(r.group).running">
                          <template v-if="findFor(r.group).running"><span class="inline-block w-3 h-3 border-2 border-info border-t-transparent rounded-full animate-spin align-[-1px] mr-1"></span>Searching…</template>
                          <template v-else>Search DigiKey</template>
                        </button>
                      </form>
                      <div class="text-[10px] text-muted mt-1">keyword finds the family; use the refine chips below to narrow to an exact spec</div>
                      <div v-if="find[r.group].error" class="text-err text-[11px] mt-1">{{ find[r.group].error }}</div>
                      <div v-if="find[r.group].results" class="mt-2">
                        <!-- active parametric refinements -->
                        <div v-if="find[r.group].filters.length" class="flex gap-1 flex-wrap items-center mb-1.5">
                          <span class="text-[10px] text-muted uppercase">refined:</span>
                          <button v-for="fl in find[r.group].filters" :key="fl.parameter_id + '|' + fl.value_id"
                                  class="chip border-ok text-ok"
                                  @click="toggleFacet(r, { parameter_id: fl.parameter_id, category_id: find[r.group].category_id, name: '' }, { id: fl.value_id, name: '' })">
                            {{ fl.label }} ✕
                          </button>
                          <button class="chip text-muted" @click="clearFacets(r)">clear</button>
                        </div>
                        <!-- refine facets (DigiKey parametric filters) -->
                        <div v-if="find[r.group].results.facets?.length" class="mb-2 flex flex-col gap-1">
                          <div v-for="facet in find[r.group].results.facets.slice(0, 6)" :key="facet.parameter_id"
                               class="flex gap-1 flex-wrap items-baseline text-[11px]">
                            <span class="text-muted w-[96px] shrink-0 text-right pr-1">{{ facet.name }}</span>
                            <button v-for="val in facet.values.slice(0, 8)" :key="val.id"
                                    class="chip" :class="facetActive(r, facet.parameter_id, val.id) ? 'border-info text-fg' : 'text-muted'"
                                    @click="toggleFacet(r, facet, val)">
                              {{ val.name }} <span class="opacity-60">{{ val.count }}</span>
                            </button>
                          </div>
                        </div>
                        <div v-if="!find[r.group].results.candidates.length" class="text-muted text-[11px]">no candidates — refine or broaden the search</div>
                        <div v-else class="overflow-x-auto">
                          <table class="text-[11px] w-full">
                            <tbody>
                              <tr v-for="c in find[r.group].results.candidates" :key="c.mpn" class="border-t border-line align-top">
                                <td class="py-1 pr-2 font-mono text-fg whitespace-nowrap">{{ c.mpn }}</td>
                                <td class="py-1 pr-2 text-muted whitespace-nowrap">{{ c.manufacturer }}</td>
                                <td class="py-1 pr-2 whitespace-nowrap">{{ c.package }}</td>
                                <td class="py-1 pr-2 whitespace-nowrap" :class="LIFE[c.lifecycle] || 'text-muted'">{{ c.lifecycle }}</td>
                                <td class="py-1 pr-2 whitespace-nowrap" :class="c.stock ? 'text-muted' : 'text-err'">stock {{ stockFmt(c.stock) }}</td>
                                <td class="py-1 pr-2 whitespace-nowrap">@1 {{ money(c.price_1) }}</td>
                                <td class="py-1 pr-1"><a v-if="c.datasheet_url" :href="c.datasheet_url" target="_blank" rel="noopener" class="text-info">ds↗</a></td>
                                <td class="py-1">
                                  <button class="chip" :class="isAdded(r, c.mpn) ? 'border-ok text-ok' : 'border-info text-info'"
                                          :disabled="isAdded(r, c.mpn) || busy" @click="addFound(r, c)">
                                    {{ isAdded(r, c.mpn) ? '✓ added' : '+ Add' }}
                                  </button>
                                </td>
                              </tr>
                            </tbody>
                          </table>
                        </div>
                      </div>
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
                            <span v-if="row.kind === 'primary'" class="chip border-info text-info ml-1">primary</span>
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
                                    :disabled="busy" @click="useAlternate(r, row.mpn)" title="make this the chosen part">use</button>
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
  </div>
</template>

<style scoped>
/* The inline ▸ caret shown only in card mode (the caret column is hidden there). */
.card-caret { display: none; }

/* Below ~800px of PANEL width (not viewport — so a split/half-width desktop also gets
   cards), the 8-column BOM table restyles into a compact card per line: a 3-column grid
   that packs the 7 fields into 4 tight rows so several parts fit on a phone screen.
   Child combinators keep this off the nested sourcing/comparison tables. */
@container (max-width: 800px) {
  .bom-table,
  .bom-table > tbody,
  .bom-table > tbody > tr,
  .bom-table > tbody > tr > td { display: block; width: auto; }
  .bom-table > thead { display: none; }
  .bom-table > tbody > tr > td.caret { display: none; }
  .card-caret { display: inline; }

  .bom-table > tbody > tr.bom-row {
    display: grid; grid-template-columns: 1fr auto auto; gap: 0 10px; align-items: baseline;
    border: 1px solid #34363b; border-radius: 8px; margin: 6px; padding: 6px 10px;
    font-size: 12.5px;
  }
  .bom-table > tbody > tr.bom-row > td {
    border: 0; padding: 1px 0; text-align: left;
    white-space: normal; max-width: none; overflow: visible;
  }
  /* Drop the per-cell labels in compact mode — position + colour carry the meaning. */
  .bom-table > tbody > tr.bom-row > td[data-label]::before { content: ""; }
  .bom-table > tbody > tr.bom-row > td[data-label="Value"]       { grid-column: 1; grid-row: 1; font-weight: 700; font-size: 14px; }
  .bom-table > tbody > tr.bom-row > td[data-label="Check"]       { grid-column: 2; grid-row: 1; text-align: right; }
  .bom-table > tbody > tr.bom-row > td[data-label="Qty"]         { grid-column: 3; grid-row: 1; text-align: right; }
  .bom-table > tbody > tr.bom-row > td[data-label="Qty"]::before { content: "×"; color: #8a8f98; }
  .bom-table > tbody > tr.bom-row > td[data-label="Footprint"]   { grid-column: 1 / -1; grid-row: 2; color: #8a8f98; }
  .bom-table > tbody > tr.bom-row > td[data-label="LCSC / MPN"]  { grid-column: 1 / 3; grid-row: 3; }
  .bom-table > tbody > tr.bom-row > td[data-label="Alts"]        { grid-column: 3; grid-row: 3; text-align: right; }
  .bom-table > tbody > tr.bom-row > td[data-label="Designators"] { grid-column: 1 / -1; grid-row: 4; color: #8a8f98; font-size: 11.5px; }

  .bom-table > tbody > tr.bom-detail { margin: -2px 6px 10px; }
  .bom-table > tbody > tr.bom-detail > td.cardfull { padding: 4px 0 0; }

  .bom-2col { grid-template-columns: 1fr !important; }
}
</style>
