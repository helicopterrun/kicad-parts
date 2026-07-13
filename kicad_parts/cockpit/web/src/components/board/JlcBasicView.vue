<script setup>
// Browse the JLCPCB Basic parts by category — the cheap-assembly parts to reach for first
// when starting a board. Value + package come from LCSC's own data (filled in the
// background); click a part to copy its LCSC#.
import { ref, computed, watch, onMounted } from 'vue'
import { getJSON, boardUrl } from '../../api'

const props = defineProps({ bid: String })
const data = ref(null)
const err = ref('')
const q = ref('')
const pkg = ref('')            // package filter
const copied = ref('')

async function load() {
  try { data.value = await getJSON(boardUrl(props.bid, 'jlc-basic')); err.value = '' }
  catch (e) { err.value = String(e); data.value = { groups: [], count: 0, valued: 0 } }
}
onMounted(load)
watch(() => props.bid, load)

const packages = computed(() => {
  const s = new Set()
  for (const g of data.value?.groups || []) for (const p of g.parts) if (p.package) s.add(p.package)
  return [...s].sort()
})
const groups = computed(() => {
  const s = q.value.trim().toLowerCase()
  return (data.value?.groups || []).map((g) => ({
    category: g.category,
    parts: g.parts.filter((p) => {
      if (pkg.value && p.package !== pkg.value) return false
      if (s && !`${p.value} ${p.mpn} ${p.package} ${p.lcsc} ${p.manufacturer}`.toLowerCase().includes(s)) return false
      return true
    }),
  })).filter((g) => g.parts.length)
})
function copy(lcsc) {
  navigator.clipboard?.writeText(lcsc)
  copied.value = lcsc
  setTimeout(() => { if (copied.value === lcsc) copied.value = '' }, 1200)
}
</script>

<template>
  <div class="h-full flex flex-col">
    <div class="flex items-center gap-3 flex-wrap px-3.5 py-2 bg-head border-b border-line text-xs">
      <span class="text-muted uppercase tracking-wider">JLCPCB Basic</span>
      <span><b class="text-fg">{{ data?.count || 0 }}</b> parts · <b class="text-ok">{{ data?.valued || 0 }}</b> with value</span>
      <span class="hidden sm:inline text-muted">pick these first — no assembly setup fee · click to copy LCSC#</span>
      <span class="flex-1"></span>
      <input v-model="q" type="search" placeholder="filter value / package / LCSC…"
             class="bg-[#2d2f34] border border-line rounded-md px-2.5 py-1.5 flex-1 sm:flex-none w-auto sm:w-[220px]" />
    </div>
    <!-- package filter -->
    <div class="flex gap-1 flex-nowrap sm:flex-wrap overflow-x-auto px-3.5 py-1.5 border-b border-line">
      <button class="chip shrink-0" :class="!pkg ? 'border-info text-fg' : 'text-muted'" @click="pkg = ''">all pkg</button>
      <button v-for="pp in packages" :key="pp" class="chip shrink-0" :class="pkg === pp ? 'border-info text-fg' : 'text-muted'"
              @click="pkg = pkg === pp ? '' : pp">{{ pp }}</button>
    </div>

    <div v-if="err" class="px-3.5 py-1.5 text-err text-xs bg-[#2a1a1a] border-b border-line">{{ err }}</div>

    <div class="flex-1 min-h-0 overflow-auto p-3">
      <div v-for="g in groups" :key="g.category" class="mb-5">
        <div class="text-fg font-semibold mb-1.5 sticky top-0 bg-bg/95 py-1 z-10">
          {{ g.category }} <span class="text-muted text-xs font-normal">({{ g.parts.length }})</span>
        </div>
        <div class="grid gap-1.5" style="grid-template-columns: repeat(auto-fill, minmax(min(150px, 100%), 1fr))">
          <button v-for="p in g.parts" :key="p.lcsc" @click="copy(p.lcsc)"
                  class="text-left border border-line rounded-md px-2 py-1.5 bg-panel hover:border-info"
                  :title="`${p.mpn}${p.manufacturer ? ' · ' + p.manufacturer : ''} — click to copy ${p.lcsc}`">
            <div class="flex items-baseline gap-1.5 min-w-0">
              <span class="font-bold text-fg text-sm truncate">{{ p.value || p.mpn }}</span>
              <span class="text-muted text-[11px] shrink-0">{{ p.package }}</span>
            </div>
            <div class="flex items-baseline gap-1.5 text-[11px]">
              <span class="text-info" :class="copied === p.lcsc ? 'text-ok' : ''">{{ copied === p.lcsc ? 'copied ✓' : p.lcsc }}</span>
              <span class="text-muted">${{ p.price }}</span>
            </div>
          </button>
        </div>
      </div>
      <div v-if="!groups.length" class="text-muted p-8 text-center">
        {{ data?.available === false ? 'JLC Basic list not installed on this host' : 'no parts match' }}
      </div>
    </div>
  </div>
</template>
