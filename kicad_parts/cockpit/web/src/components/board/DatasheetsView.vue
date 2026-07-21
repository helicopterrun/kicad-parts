<script setup>
import { ref, computed, watch, inject, onMounted } from 'vue'
import { getJSON, sendJSON, sendBody, boardUrl } from '../../api'

const props = defineProps({ bid: String })
const nav = inject('nav', null)

const items = ref([])
const poppler = ref(true)
const idx = ref(-1)
const meta = ref(null)
const page = ref(1)
const full = ref(false)
const tocOpen = ref(false)
const hits = ref(null)
const q = ref('')
const msg = ref('')
const dsFile = ref(null)
const url = ref('')
const saveAs = ref('')
const importing = ref(false)
const importMsg = ref('')
const dragOver = ref(false)

const SECKW = {
  pinout: ['pinout', 'pin configuration', 'pin description', 'pin assignment', 'pin definition'],
  'abs-max': ['absolute maximum'],
  'typical-app': ['typical application', 'application information', 'application circuit', 'application schematic'],
  layout: ['layout', 'land pattern', 'recommended footprint'],
}
const SECLABEL = { 'abs-max': 'Abs-max', 'typical-app': 'Typical app', layout: 'Layout' }

const imgSrc = computed(() => idx.value < 0 ? '' : boardUrl(props.bid, `datasheet.png?ds=${idx.value}&page=${page.value}`))
const pdfUrl = computed(() => boardUrl(props.bid, `datasheet.pdf?ds=${idx.value}`))

async function loadList(selectName = '') {
  try {
    const d = await getJSON(boardUrl(props.bid, 'datasheets'))
    items.value = d.items; poppler.value = d.poppler
    if (!d.poppler) { msg.value = 'datasheet rendering needs poppler (pdftoppm)'; return }
    if (!d.items.length) { msg.value = 'no datasheets in the repo'; return }
    const pick = selectName ? d.items.find((it) => it.name === selectName || it.name.endsWith('/' + selectName)) : null
    if (pick) { await load(pick.i); return }
    if (idx.value < 0) await load(d.items[0].i)
    else if (!d.items.some((it) => it.i === idx.value)) await load(d.items[0].i)
  } catch { msg.value = 'error loading datasheets' }
}
async function load(i) {
  idx.value = i; meta.value = null; hits.value = null; q.value = ''; msg.value = 'loading…'
  try { meta.value = await getJSON(boardUrl(props.bid, 'datasheet?ds=' + i)) }
  catch { msg.value = 'could not read datasheet'; return }
  page.value = 1; full.value = false; msg.value = ''
}
function go(d) { if (meta.value) page.value = Math.max(1, Math.min(page.value + d, meta.value.n)) }
function jump(p) { page.value = p; full.value = false }
function secPage(key) {
  const toc = meta.value?.toc || [], kw = SECKW[key] || []
  if (toc.length) {
    for (const e of toc) { const t = e[1].toLowerCase(); for (const k of kw) if (t.includes(k)) return e[2] }
    return null
  }
  const arr = (meta.value?.sections || {})[key] || []
  return arr.length ? arr[0] : null
}
const pinoutChips = computed(() => {
  const figs = meta.value?.figs || [], seen = {}, out = []
  if (figs.length) {
    for (const [pg, pks] of figs) for (const pk of pks) if (!(pk in seen)) { seen[pk] = pg; out.push({ label: pk, page: pg }) }
  } else { const pp = secPage('pinout'); if (pp) out.push({ label: 'Pinout', page: pp }) }
  return out
})
const secChips = computed(() => ['abs-max', 'typical-app', 'layout'].map((k) => ({ label: SECLABEL[k], page: secPage(k) })).filter((c) => c.page))

async function doSearch() {
  if (idx.value < 0 || q.value.trim().length < 2) { hits.value = null; return }
  hits.value = 'searching'
  try { hits.value = (await getJSON(boardUrl(props.bid, `datasheet/search?ds=${idx.value}&q=${encodeURIComponent(q.value.trim())}`))).pages || [] }
  catch { hits.value = [] }
  if (Array.isArray(hits.value) && hits.value.length) jump(hits.value[0])
}

function importResultText(j) {
  if (j.ingested) return `saved ${j.name} · indexed ${j.pages || 0}p`
  return `saved ${j.name}${j.ingest_error ? ' · index later: ' + j.ingest_error : ''}`
}

async function uploadFile(file) {
  if (!file || importing.value) return
  if (!file.name.toLowerCase().endsWith('.pdf')) { importMsg.value = 'select a PDF'; return }
  importing.value = true; importMsg.value = 'uploading…'
  try {
    const j = await sendBody(boardUrl(props.bid, `datasheet/upload?name=${encodeURIComponent(file.name)}`),
      'POST', file, file.type || 'application/pdf')
    importMsg.value = importResultText(j)
    await loadList(j.name)
  } catch (e) {
    importMsg.value = e.message || 'upload failed'
  } finally {
    importing.value = false
    if (dsFile.value) dsFile.value.value = ''
  }
}

async function importUrl() {
  const u = url.value.trim()
  if (!u || importing.value) return
  importing.value = true; importMsg.value = 'pulling…'
  try {
    const j = await sendJSON(boardUrl(props.bid, 'datasheet/import'), 'POST',
      { url: u, name: saveAs.value.trim() })
    importMsg.value = importResultText(j)
    url.value = ''; saveAs.value = ''
    await loadList(j.name)
  } catch (e) {
    importMsg.value = e.message || 'import failed'
  } finally {
    importing.value = false
  }
}

function onDrop(e) {
  dragOver.value = false
  const file = [...(e.dataTransfer?.files || [])].find((f) => f.name.toLowerCase().endsWith('.pdf'))
  uploadFile(file)
}

watch(() => props.bid, () => { idx.value = -1; loadList() })
function applyRequest(req) {
  if (!req) return
  nav.dsRequest.value = null   // consume — a later remount must not replay it
  load(req.ds).then(() => { if (req.page) jump(req.page) })
}
if (nav) watch(() => nav.dsRequest.value, applyRequest)
onMounted(async () => {
  await loadList()
  // a deep-link fired while this tab was unmounted (e.g. Review page-cite chip)
  if (nav) applyRequest(nav.dsRequest.value)
})
</script>

<template>
  <div class="h-full flex flex-col">
    <div class="flex gap-2 items-center flex-wrap px-3 py-2 bg-head border-b border-line">
      <span class="text-muted">Datasheet</span>
      <select :value="idx" @change="load(+$event.target.value)"
              class="bg-[#2d2f34] border border-line rounded-md px-2.5 py-1.5 max-w-[40vw]">
        <option v-for="it in items" :key="it.i" :value="it.i">{{ it.name }}</option>
      </select>
      <div class="relative">
        <button class="btn" @click="tocOpen = !tocOpen" v-if="meta?.toc?.length">Contents ▾</button>
        <div v-if="tocOpen && meta?.toc?.length"
             class="absolute top-full left-0 mt-1.5 z-40 bg-panel border border-line rounded-lg p-1.5 min-w-[300px] max-w-[88vw] max-h-[72vh] overflow-auto shadow-2xl">
          <button v-for="(e, i) in meta.toc" :key="i" @click="jump(e[2]); tocOpen = false"
                  class="block w-full text-left px-2.5 py-2 rounded hover:bg-[#2d2f34] whitespace-nowrap">
            <span class="text-info mr-2">p{{ e[2] }}</span>{{ e[0] }} {{ e[1] }}
          </button>
        </div>
      </div>
      <button class="btn" @click="jump(1)">⤒ Top</button>
      <button class="btn" @click="go(-1)">◀</button>
      <span class="text-muted">{{ meta ? `p ${page} / ${meta.n}` : '—' }}</span>
      <button class="btn" @click="go(1)">▶</button>
      <button class="btn" @click="full = !full">{{ full ? 'Fit' : '1:1' }}</button>
      <input v-model="q" type="search" placeholder="find in doc…" @keydown.enter="doSearch"
             class="bg-[#2d2f34] border border-line rounded-md px-2.5 py-1.5 w-[130px]" />
      <span class="inline-flex flex-wrap gap-1 items-center text-muted text-xs">
        <template v-if="Array.isArray(hits)">
          <span v-if="!hits.length">no matches</span>
          <span v-else>{{ hits.length }} hit{{ hits.length > 1 ? 's' : '' }}:</span>
          <button v-for="pg in (Array.isArray(hits) ? hits.slice(0, 15) : [])" :key="pg" class="chip" @click="jump(pg)">p{{ pg }}</button>
        </template>
        <span v-else-if="hits === 'searching'">searching…</span>
      </span>
      <a class="btn" :href="pdfUrl" target="_blank" rel="noopener">Open ↗</a>
    </div>

    <div class="flex gap-2 items-center flex-wrap px-3 py-2 bg-panel border-b border-line"
         :class="dragOver ? 'outline outline-2 outline-info outline-offset-[-3px]' : ''"
         @dragover.prevent="dragOver = true" @dragleave="dragOver = false" @drop.prevent="onDrop">
      <input ref="dsFile" type="file" accept="application/pdf" class="hidden" @change="uploadFile($event.target.files?.[0])" />
      <button class="btn" :disabled="importing" @click="dsFile?.click()">Upload PDF</button>
      <span class="text-muted text-xs">or drop PDF here</span>
      <input v-model="url" type="url" placeholder="https://… datasheet PDF"
             class="bg-[#2d2f34] border border-line rounded-md px-2.5 py-1.5 min-w-[220px] flex-1" />
      <input v-model="saveAs" placeholder="filename.pdf"
             class="bg-[#2d2f34] border border-line rounded-md px-2.5 py-1.5 w-[150px]" />
      <button class="btn" :disabled="importing || !url.trim()" @click="importUrl">Pull URL</button>
      <span v-if="importMsg" class="text-xs" :class="/failed|select|required|invalid|download/i.test(importMsg) ? 'text-warn' : 'text-muted'">{{ importMsg }}</span>
    </div>

    <div v-if="pinoutChips.length || secChips.length" class="flex flex-wrap gap-1.5 items-center px-3 py-1.5 bg-head border-b border-line">
      <span class="text-muted text-xs" v-if="pinoutChips.length">Pinouts:</span>
      <button v-for="c in pinoutChips" :key="'p' + c.label" class="chip border-info text-[#cfe0e5]" @click="jump(c.page)">{{ c.label }}</button>
      <button v-for="c in secChips" :key="'s' + c.label" class="chip" @click="jump(c.page)">{{ c.label }}</button>
    </div>

    <div class="flex-1 min-h-0 bg-[#11141a]" :class="full ? 'overflow-auto block' : 'overflow-hidden flex items-center justify-center p-2.5'">
      <img v-if="idx >= 0 && !msg" :src="imgSrc" alt="datasheet page"
           :class="full ? 'max-w-none' : 'max-w-full max-h-full object-contain'" class="block rounded mx-auto" />
      <span v-else class="text-muted p-4">{{ msg }}</span>
    </div>
  </div>
</template>
