<script setup>
// Reusable part finder: keyword search DigiKey (+ Mouser) with parametric refine chips.
// Used two ways — standalone discovery on the Parts tab, and (with `addable` + `matchMpn`)
// inside a BOM line's alternates, where it auto-prefills the part's specs and emits `add`.
import { ref, reactive } from 'vue'
import { sendJSON, boardUrl } from '../../api'

const props = defineProps({
  bid: String,
  initialQuery: { type: String, default: '' },
  matchMpn: { type: String, default: '' },        // auto-prefill from an existing part's specs
  value: { type: String, default: '' },           // …or parse an R/C/L value when there's no MPN
  kind: { type: String, default: '' },            // resistor | capacitor | inductor
  addable: { type: Boolean, default: false },      // show the add button and emit `add`
  addLabel: { type: String, default: '+ Add' },    // button text ("Use" when assigning a primary)
  addedMpns: { type: Array, default: () => [] },   // MPNs already added (→ "✓ added")
})
const emit = defineEmits(['add'])

const q = ref(props.initialQuery)
const filters = reactive([])     // [{ parameter_id, value_id, label }]
const categoryId = ref(null)
const results = ref(null)
const running = ref(false)
const error = ref('')

async function run(allowAuto = false) {
  const query = q.value.trim()
  if (!query) return
  const wantAuto = allowAuto && !filters.length     // the initial search, no manual refine yet
  running.value = true; error.value = ''
  const body = { q: query, limit: 20, category_id: categoryId.value, filters }
  if (wantAuto) {                                   // auto-refine from an MPN's specs, else a parsed value
    if (props.matchMpn) body.match_mpn = props.matchMpn
    else if (props.value && props.kind) { body.value = props.value; body.kind = props.kind }
  }
  try {
    const res = await sendJSON(boardUrl(props.bid, 'bom/search'), 'POST', body)
    results.value = res
    if (wantAuto && res.applied?.length) {          // reflect auto-applied specs as chips
      filters.splice(0, filters.length, ...res.applied.map((a) => ({ parameter_id: a.parameter_id, value_id: a.value_id, label: a.label })))
      categoryId.value = res.applied[0].category_id
    }
  } catch (e) { error.value = String(e) } finally { running.value = false }
}
const isAdded = (mpn) => props.addedMpns.includes(mpn)
function add(c) { if (!isAdded(c.mpn)) emit('add', c) }
function toggleFacet(facet, val) {
  const i = filters.findIndex((x) => x.parameter_id === facet.parameter_id && x.value_id === val.id)
  if (i >= 0) filters.splice(i, 1)
  else { filters.push({ parameter_id: facet.parameter_id, value_id: val.id, label: `${facet.name}: ${val.name}` }); categoryId.value = facet.category_id }
  if (!filters.length) categoryId.value = null
  run()
}
const facetActive = (pid, vid) => filters.some((x) => x.parameter_id === pid && x.value_id === vid)
function clearFacets() { filters.splice(0); categoryId.value = null; run() }

const money = (v) => (v == null ? '—' : '$' + Number(v).toFixed(v < 1 ? 4 : 2))
const stockFmt = (v) => (v == null ? '?' : Number(v).toLocaleString())
const LIFE = { Active: 'text-ok', NRND: 'text-warn', EOL: 'text-err', Obsolete: 'text-err' }
const hideImg = (e) => { e.target.style.display = 'none' }
</script>

<template>
  <div class="border border-line rounded-lg p-3 bg-panel text-[11px]">
    <form class="flex gap-1.5 flex-wrap items-center" @submit.prevent="run(true)">
      <input v-model="q" placeholder="find a part — e.g. 10uF 1210 X7R 25V · 100k 0402 1% · 3.3V LDO SOT-23"
             class="bg-[#2d2f34] border border-line rounded px-2.5 py-1.5 flex-1 min-w-[240px] text-xs" />
      <button class="btn" type="submit" :disabled="running">
        <template v-if="running"><span class="inline-block w-3 h-3 border-2 border-info border-t-transparent rounded-full animate-spin align-[-1px] mr-1"></span>Searching…</template>
        <template v-else>Search DigiKey + Mouser</template>
      </button>
    </form>
    <div class="text-[10px] text-muted mt-1">keyword finds the family; refine with the parametric chips to narrow to an exact spec</div>
    <div v-if="error" class="text-err mt-1">{{ error }}</div>

    <div v-if="results" class="mt-2">
      <!-- active refinements -->
      <div v-if="filters.length" class="flex gap-1 flex-wrap items-center mb-1.5">
        <span class="text-[10px] text-muted uppercase">refined:</span>
        <button v-for="fl in filters" :key="fl.parameter_id + '|' + fl.value_id" class="chip border-ok text-ok"
                @click="toggleFacet({ parameter_id: fl.parameter_id, category_id: categoryId, name: '' }, { id: fl.value_id, name: '' })">{{ fl.label }} ✕</button>
        <button class="chip text-muted" @click="clearFacets">clear</button>
      </div>
      <!-- parametric refine facets -->
      <div v-if="results.facets?.length" class="mb-2 flex flex-col gap-1">
        <div v-for="facet in results.facets.slice(0, 7)" :key="facet.parameter_id" class="flex gap-1 flex-wrap items-baseline">
          <span class="text-muted w-[110px] shrink-0 text-right pr-1">{{ facet.name }}</span>
          <button v-for="val in facet.values.slice(0, 10)" :key="val.id"
                  class="chip" :class="facetActive(facet.parameter_id, val.id) ? 'border-info text-fg' : 'text-muted'"
                  @click="toggleFacet(facet, val)">{{ val.name }} <span class="opacity-60">{{ val.count }}</span></button>
        </div>
      </div>
      <!-- results -->
      <div v-if="!results.candidates.length" class="text-muted">no candidates — refine or broaden the search</div>
      <div v-else class="overflow-x-auto">
        <table class="w-full">
          <tbody>
            <tr v-for="c in results.candidates" :key="c.distributor + c.mpn" class="border-t border-line align-top">
              <td class="py-1 pr-2">
                <img v-if="c.image_url" :src="c.image_url" loading="lazy" @error="hideImg" alt=""
                     class="w-8 h-8 object-contain bg-white rounded border border-line" />
              </td>
              <td class="py-1 pr-2 font-mono text-fg whitespace-nowrap">
                <a v-if="c.url" :href="c.url" target="_blank" rel="noopener" class="hover:underline">{{ c.mpn }} ↗</a>
                <span v-else>{{ c.mpn }}</span>
                <span v-if="c.basic" class="badge border-ok text-ok ml-1" title="JLCPCB Basic — no per-part assembly setup fee">JLC Basic</span>
              </td>
              <td class="py-1 pr-2 text-muted whitespace-nowrap">{{ c.manufacturer }}</td>
              <td class="py-1 pr-2 text-muted">{{ c.description }}</td>
              <td class="py-1 pr-2 whitespace-nowrap">{{ c.package }}</td>
              <td class="py-1 pr-2 whitespace-nowrap" :class="LIFE[c.lifecycle] || 'text-muted'">{{ c.lifecycle }}</td>
              <td class="py-1 pr-2"><span class="chip border-line text-muted">{{ c.distributor }}</span></td>
              <td class="py-1 pr-2 whitespace-nowrap" :class="c.stock ? 'text-muted' : 'text-err'">stock {{ stockFmt(c.stock) }}</td>
              <td class="py-1 pr-2 whitespace-nowrap">@1 {{ money(c.price_1) }}</td>
              <td class="py-1 pr-2"><a v-if="c.datasheet_url" :href="c.datasheet_url" target="_blank" rel="noopener" class="text-info">ds↗</a></td>
              <td v-if="addable" class="py-1">
                <button class="chip" :class="isAdded(c.mpn) ? 'border-ok text-ok' : 'border-info text-info'"
                        :disabled="isAdded(c.mpn)" @click="add(c)">
                  {{ isAdded(c.mpn) ? '✓ added' : addLabel }}
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  </div>
</template>
