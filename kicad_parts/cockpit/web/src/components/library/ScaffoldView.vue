<script setup>
import { ref, reactive } from 'vue'
import { useLib } from '../../stores/lib'
import { getJSON, libUrl } from '../../api'

const lib = useLib()
const ETYPES = ['passive', 'input', 'output', 'bidirectional', 'power_in', 'power_out',
  'tri_state', 'open_collector', 'open_emitter', 'no_connect', 'unspecified', 'free']
const SIDES = ['', 'L', 'R', 'T', 'B']

const meta = reactive({ name: '', ref_prefix: 'U', value: '', fp_filters: '', description: '' })
const blank = () => ({ number: '', name: '', etype: 'passive', side: '' })
const pins = ref([blank(), blank()])
const dsFile = ref('')
const dsPkg = ref('')
const note = ref('')
const result = ref(null)

async function seed() {
  if (!dsFile.value.trim()) { note.value = 'enter a datasheet filename from the parts Datasheets/'; return }
  note.value = 'extracting…'
  let r
  try {
    r = await getJSON(libUrl(`datasheet/pins?file=${encodeURIComponent(dsFile.value.trim())}` +
      (dsPkg.value ? '&package=' + encodeURIComponent(dsPkg.value) : '')))
  } catch (e) { note.value = 'extraction failed: ' + e; return }
  if (r.pins?.length) {
    pins.value = r.pins.map((p) => ({ number: p.number, name: p.name, etype: p.etype, side: '' }))
    if (!meta.name) meta.name = dsFile.value.replace(/\.pdf$/i, '')
  }
  const av = r.packages_available || []
  note.value = `${r.confidence} draft · ${r.pins?.length || 0} pins` +
    (av.length > 1 ? ` · packages: ${av.join(', ')}` : '') +
    (r.warnings?.length ? ` — ${r.warnings.join(' ')}` : '')
}
async function generate() {
  result.value = null; note.value = ''
  if (!meta.name) { note.value = 'name required'; return }
  const cleaned = pins.value.filter((p) => p.number.trim())
  try { result.value = await lib.scaffold({ ...meta }, cleaned) }
  catch (e) { note.value = 'scaffold failed: ' + e }
}
</script>

<template>
  <div class="h-full overflow-auto p-3 max-w-[760px]">
    <div class="grid grid-cols-2 gap-2">
      <label class="text-muted text-xs">Name *<input v-model="meta.name" class="w-full bg-[#2d2f34] border border-line rounded-md px-2 py-1.5 text-fg" placeholder="MY_PART" /></label>
      <label class="text-muted text-xs">Reference prefix<input v-model="meta.ref_prefix" class="w-full bg-[#2d2f34] border border-line rounded-md px-2 py-1.5 text-fg" /></label>
      <label class="text-muted text-xs">Value<input v-model="meta.value" class="w-full bg-[#2d2f34] border border-line rounded-md px-2 py-1.5 text-fg" /></label>
      <label class="text-muted text-xs">ki_fp_filters (glob)<input v-model="meta.fp_filters" class="w-full bg-[#2d2f34] border border-line rounded-md px-2 py-1.5 text-fg" placeholder="SOT?23*" /></label>
    </div>
    <label class="text-muted text-xs block mt-2">Description<input v-model="meta.description" class="w-full bg-[#2d2f34] border border-line rounded-md px-2 py-1.5 text-fg" /></label>

    <div class="flex gap-2 items-center mt-3">
      <input v-model="dsFile" placeholder="seed pins from datasheet (e.g. ap2112k-3.3.pdf)" class="flex-1 bg-[#2d2f34] border border-line rounded-md px-2 py-1.5" />
      <input v-model="dsPkg" placeholder="package" class="w-28 bg-[#2d2f34] border border-line rounded-md px-2 py-1.5" />
      <button class="btn" @click="seed">Seed pins ⤓</button>
    </div>
    <div v-if="note" class="text-warn text-xs mt-1">{{ note }}</div>

    <table class="w-full text-sm mt-3">
      <thead><tr class="text-muted text-left"><th class="p-1">#</th><th>name</th><th>type</th><th>side</th><th></th></tr></thead>
      <tbody>
        <tr v-for="(p, i) in pins" :key="i" class="border-t border-line">
          <td class="p-1"><input v-model="p.number" class="w-12 bg-[#2d2f34] border border-line rounded px-1.5 py-1" /></td>
          <td><input v-model="p.name" class="w-full bg-[#2d2f34] border border-line rounded px-1.5 py-1" /></td>
          <td><select v-model="p.etype" class="bg-[#2d2f34] border border-line rounded px-1.5 py-1"><option v-for="e in ETYPES" :key="e">{{ e }}</option></select></td>
          <td><select v-model="p.side" class="bg-[#2d2f34] border border-line rounded px-1.5 py-1"><option v-for="s in SIDES" :key="s" :value="s">{{ s || 'auto' }}</option></select></td>
          <td><button class="chip" @click="pins.splice(i, 1)">✕</button></td>
        </tr>
      </tbody>
    </table>
    <div class="flex gap-2 mt-2">
      <button class="btn" @click="pins.push(blank())">+ pin</button>
      <span class="flex-1"></span>
      <button class="btn btn-primary" @click="generate">Generate</button>
    </div>

    <div v-if="result" class="mt-3 p-2.5 rounded-lg border" :class="result.style_issues?.length ? 'border-warn' : 'border-ok'">
      <div class="text-ok">✓ scaffolded {{ result.lib_id }} ({{ result.pin_count }} pins)</div>
      <div v-for="(m, i) in result.style_issues" :key="i" class="text-warn text-xs">! {{ m }}</div>
      <div class="text-muted text-xs mt-1">Open in KiCad to beautify; pinout/electrical type are already correct.</div>
    </div>
  </div>
</template>
