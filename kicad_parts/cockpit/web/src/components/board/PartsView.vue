<script setup>
import { ref, reactive, computed, watch, inject, onMounted } from 'vue'
import { getJSON, boardUrl } from '../../api'
import { useLive } from '../../stores/live'
import PartSearch from './PartSearch.vue'
import DatasheetImportInline from './DatasheetImportInline.vue'

const props = defineProps({ bid: String })
const live = useLive()
const nav = inject('nav', null)
const showSearch = ref(false)

const data = ref(null)
const q = ref('')
const missOnly = ref(false)
const lightbox = ref(null)
const pins = reactive({})          // slug -> {loading, data?, error?}
const SECLABEL = { 'abs-max': 'Abs-max', 'typical-app': 'Typical app', layout: 'Layout' }

async function load() {
  try { data.value = await getJSON(boardUrl(props.bid, 'parts')) }
  catch { data.value = { parts: [], coverage: { total: 0, with_ds: 0, missing: [] } } }
}
const cov = computed(() => data.value?.coverage || { total: 0, with_ds: 0, missing: [] })
function usedOnBoard(p) {
  return (p.qty || 0) > 0 || (p.refs || []).length > 0
}
const shown = computed(() => {
  const s = q.value.trim().toLowerCase()
  return (data.value?.parts || []).filter((p) => {
    if (missOnly.value && p.datasheet) return false
    if (s && !`${p.part} ${p.value || ''} ${p.lcsc || ''} ${p.description || ''} ${p.qty || ''} ${(p.refs || []).join(' ')}`.toLowerCase().includes(s)) return false
    return true
  }).slice().sort((a, b) => Number(usedOnBoard(b)) - Number(usedOnBoard(a)) || (a.part || '').localeCompare(b.part || ''))
})
function figUrl(slug, path) {
  return boardUrl(props.bid, `ds-figure.png?slug=${encodeURIComponent(slug)}&path=${encodeURIComponent(path)}`)
}
// Product photo (cached locally on first view). Prefer LCSC# — it resolves precisely, where
// a bare passive value like "10uF" as an MPN would keyword-match junk.
function partImg(p) {
  const mpn = p.lcsc ? '' : (p.part || '')
  return boardUrl(props.bid, `part/image?mpn=${encodeURIComponent(mpn)}&lcsc=${encodeURIComponent(p.lcsc || '')}`)
}
const hideImg = (e) => { e.target.style.display = 'none' }
function pageThumb(ds) {
  return boardUrl(props.bid, `datasheet.png?ds=${ds.dsidx}&page=${ds.sections.pinout}`)
}
function pinoutPage(ds) { return ds.pinouts?.[0]?.page || ds.sections?.pinout || 1 }
function openDS(ds, page) { if (ds.dsidx != null && nav) nav.openDatasheet(ds.dsidx, page || 1) }
async function imported() { await load() }
async function togglePins(p) {
  const slug = p.datasheet.slug
  if (pins[slug]) { delete pins[slug]; return }
  const pkg = p.datasheet.packages?.length === 1 ? p.datasheet.packages[0] : ''
  pins[slug] = { loading: true }
  try {
    pins[slug] = {
      loading: false,
      data: await getJSON(boardUrl(props.bid, `part/pins?slug=${encodeURIComponent(slug)}${pkg ? '&package=' + encodeURIComponent(pkg) : ''}`)),
    }
  } catch (e) { pins[slug] = { loading: false, error: String(e) } }
}
const confColor = { medium: 'text-ok', low: 'text-warn', none: 'text-err' }

watch(() => props.bid, load)
watch(() => live.partsEpoch, load)
onMounted(load)
</script>

<template>
  <div class="h-full flex flex-col">
    <div class="flex items-center gap-3 flex-wrap px-3.5 py-2 bg-head border-b border-line">
      <span class="text-muted">Parts</span>
      <span class="text-xs"><b class="text-fg">{{ cov.total }}</b> parts ·
        <b class="text-fg">{{ shown.filter(usedOnBoard).length }}</b> on board ·
        <b class="text-ok">{{ cov.with_ds }}</b> with datasheet ·
        <b class="text-err">{{ cov.missing.length }}</b> missing</span>
      <span class="flex-1"></span>
      <button class="btn" :class="showSearch ? 'btn-primary' : ''" @click="showSearch = !showSearch">🔍 Find a part</button>
      <label class="text-muted text-xs cursor-pointer"><input type="checkbox" v-model="missOnly" /> missing only</label>
      <input v-model="q" type="search" placeholder="filter parts…"
             class="bg-[#2d2f34] border border-line rounded-md px-2.5 py-1.5 w-[150px]" />
    </div>

    <div v-if="showSearch" class="px-3 pt-3 shrink-0">
      <PartSearch :bid="bid" />
    </div>

    <div class="flex-1 min-h-0 overflow-auto p-3 grid gap-2.5 content-start"
         style="grid-template-columns: repeat(auto-fill, minmax(min(300px, 100%), 1fr))">
      <div v-for="p in shown" :key="p.part"
           class="bg-panel border border-line border-l-[3px] rounded-lg px-3 py-2.5"
           :class="p.datasheet ? 'border-l-ok' : 'border-l-[#4a2a2a]'">
        <div class="flex gap-2 items-center mb-1">
          <img :src="partImg(p)" loading="lazy" @error="hideImg" alt=""
               class="w-9 h-9 shrink-0 object-contain bg-white rounded border border-line" />
          <span class="font-bold text-sm">{{ p.part }}</span>
          <span v-if="p.value" class="text-muted">{{ p.value }}</span>
          <span class="flex-1"></span>
          <span class="text-[10px] uppercase tracking-wide text-info bg-[#1e2a38] rounded-full px-1.5">{{ p.source }}</span>
        </div>
        <div v-if="p.description" class="text-muted text-xs mb-1 break-words" :title="p.description">{{ p.description }}</div>
        <div class="my-1.5 rounded-md border border-line bg-[#11141a] px-2 py-1.5 text-xs">
          <div class="flex items-baseline gap-2 flex-wrap">
            <span class="text-muted uppercase tracking-wide text-[10px]">Usage</span>
            <span v-if="usedOnBoard(p)" class="font-semibold text-fg">Qty {{ p.qty || p.refs.length }}</span>
            <span v-else class="text-muted">not in board BOM</span>
          </div>
          <div v-if="p.refs?.length" class="mt-1 text-muted font-mono break-words" title="reference designators">
            {{ p.refs.join(', ') }}
          </div>
        </div>
        <div v-if="p.lcsc && p.lcsc !== p.part" class="text-muted text-xs">LCSC {{ p.lcsc }}</div>

        <template v-if="p.datasheet">
          <div class="text-muted text-xs my-1.5 break-all">
            {{ p.datasheet.pdf }}<span v-if="p.datasheet.page_count"> · {{ p.datasheet.page_count }}p</span>
          </div>
          <div class="flex gap-1.5 flex-wrap my-1.5">
            <template v-if="p.datasheet.pinouts?.length">
              <div v-for="f in p.datasheet.pinouts" :key="f.path">
                <img :src="figUrl(p.datasheet.slug, f.path)" loading="lazy"
                     @click="lightbox = figUrl(p.datasheet.slug, f.path)"
                     class="w-[84px] h-16 object-contain p-0.5 bg-[#11141a] border border-line rounded cursor-pointer hover:border-info" />
                <div class="text-[10px] text-muted text-center w-[84px] -mt-1">{{ f.package || ('p' + f.page) }}</div>
              </div>
            </template>
            <div v-else-if="p.datasheet.sections?.pinout && p.datasheet.dsidx != null">
              <img :src="pageThumb(p.datasheet)" loading="lazy" @click="lightbox = pageThumb(p.datasheet)"
                   class="w-[84px] h-16 object-contain p-0.5 bg-[#11141a] border border-line rounded cursor-pointer hover:border-info" />
              <div class="text-[10px] text-muted text-center w-[84px] -mt-1">Pinout p{{ p.datasheet.sections.pinout }}</div>
            </div>
          </div>
          <div class="flex gap-1.5 flex-wrap mt-1.5">
            <button class="chip border-info text-[#cfe0e5]" @click="openDS(p.datasheet, pinoutPage(p.datasheet))">Datasheet ↗</button>
            <button class="chip" @click="togglePins(p)">Pins ▾</button>
            <template v-for="(label, k) in SECLABEL" :key="k">
              <button v-if="p.datasheet.sections?.[k]" class="chip" @click="openDS(p.datasheet, p.datasheet.sections[k])">{{ label }}</button>
            </template>
          </div>
          <div v-if="pins[p.datasheet.slug]" class="mt-2 border-t border-dashed border-line pt-1.5 text-xs">
            <span v-if="pins[p.datasheet.slug].loading">extracting…</span>
            <span v-else-if="pins[p.datasheet.slug].error" class="text-warn">extraction failed</span>
            <template v-else>
              <span class="uppercase text-[11px]" :class="confColor[pins[p.datasheet.slug].data.confidence]">
                pin draft · {{ pins[p.datasheet.slug].data.confidence }}
                <span v-if="pins[p.datasheet.slug].data.package"> · {{ pins[p.datasheet.slug].data.package }}</span>
              </span>
              <table class="my-1"><tbody>
                <tr v-for="(pp, i) in pins[p.datasheet.slug].data.pins" :key="i">
                  <td class="text-info text-right pr-2">{{ pp.number }}</td>
                  <td class="pr-2">{{ pp.name }}</td>
                  <td class="text-muted">{{ pp.etype }}</td>
                </tr>
              </tbody></table>
              <div v-for="(w, i) in pins[p.datasheet.slug].data.warnings" :key="i" class="text-warn text-[11px]">! {{ w }}</div>
            </template>
          </div>
        </template>
        <div v-else class="text-muted text-xs mt-1">
          no local datasheet
          <DatasheetImportInline :bid="bid" :name="p.part || p.value || 'datasheet'" compact @imported="imported" />
        </div>
      </div>
      <div v-if="!shown.length" class="text-muted p-8 text-center col-span-full">no parts match</div>
    </div>

    <div v-if="lightbox" class="fixed inset-0 z-50 bg-black/80 flex items-center justify-center p-5" @click="lightbox = null">
      <img :src="lightbox" class="max-w-[96vw] max-h-[92vh] rounded-md bg-white" />
    </div>
  </div>
</template>
