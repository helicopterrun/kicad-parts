<script setup>
import { ref, onMounted } from 'vue'
import { useLib } from '../../stores/lib'
import { getJSON, libUrl } from '../../api'

const lib = useLib()
const COLS = [
  { key: 'wishlist', label: 'Wishlist' },
  { key: 'workbench', label: 'Workbench' },
  { key: 'library', label: 'Library' },
]
const PREV = { workbench: 'wishlist', library: 'workbench' }
const projects = ref([])
const syncSel = ref({})

async function forward(r, col) {
  if (col === 'wishlist') return lib.setStage(r.id, 'workbench')
  if (col === 'workbench') {
    const res = await lib.promote(r.id)
    if (!res.ok) alert('Not ready to promote — missing: ' + (res.missing || []).join(', '))
  }
}
async function doSync(r) {
  const proj = syncSel.value[r.id]
  if (!proj) return
  const res = await lib.sync(r.id, proj)
  alert(res.message || (res.ok ? 'synced' : 'no change'))
}
onMounted(async () => { try { projects.value = (await getJSON(libUrl('projects'))).projects } catch { /* */ } })
</script>

<template>
  <div class="h-full overflow-auto p-3 grid gap-3" style="grid-template-columns: repeat(3, 1fr)">
    <div v-for="c in COLS" :key="c.key" class="flex flex-col min-h-0">
      <div class="text-muted text-xs uppercase tracking-wider mb-2">{{ c.label }} ({{ lib.byStage(c.key).length }})</div>
      <div class="flex flex-col gap-2">
        <div v-for="r in lib.byStage(c.key)" :key="r.id" class="bg-panel border border-line rounded-lg p-2.5">
          <div class="flex items-baseline gap-2">
            <span class="font-bold">{{ r.mpn || r.function || r.id }}</span>
            <span class="flex-1"></span>
            <span v-if="r.ready" class="text-ok text-xs">ready</span>
            <span v-else class="text-warn text-xs" :title="(r.missing || []).join(', ')">needs {{ (r.missing || []).length }}</span>
          </div>
          <div v-if="r.function && r.mpn" class="text-muted text-xs">{{ r.function }}</div>
          <div v-if="r.lib_id" class="text-info text-xs break-all">{{ r.lib_id }}</div>
          <div v-if="r.fp_id" class="text-muted text-xs break-all">{{ r.fp_id }}</div>
          <div class="flex gap-1.5 mt-2 flex-wrap items-center">
            <button v-if="PREV[c.key]" class="chip" title="move back" @click="lib.setStage(r.id, PREV[c.key])">←</button>
            <button v-if="c.key !== 'library'" class="chip" title="advance" @click="forward(r, c.key)">→</button>
            <button class="chip" title="delete" @click="lib.del(r.id)">✕</button>
            <template v-if="c.key === 'library' && projects.length">
              <select v-model="syncSel[r.id]" class="bg-[#2d2f34] border border-line rounded px-1.5 py-0.5 text-xs">
                <option value="">sync to…</option>
                <option v-for="p in projects" :key="p.name" :value="p.name">{{ p.name }}</option>
              </select>
              <button class="chip" @click="doSync(r)">Sync</button>
            </template>
          </div>
        </div>
        <div v-if="!lib.byStage(c.key).length" class="text-muted text-xs italic">empty</div>
      </div>
    </div>
  </div>
</template>
