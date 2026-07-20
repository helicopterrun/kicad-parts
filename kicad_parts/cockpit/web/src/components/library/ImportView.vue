<script setup>
import { reactive, ref } from 'vue'
import { useLib } from '../../stores/lib'

const lib = useLib()
const form = reactive({ source: '', name: '' })
const busy = ref(false)
const status = ref('')
const result = ref(null)

async function runImport() {
  const source = form.source.trim()
  if (!source) { status.value = 'source is required'; return }
  busy.value = true; status.value = 'importing library...'; result.value = null
  try {
    result.value = await lib.post('import', { source, name: form.name.trim() })
    status.value = ''
  } catch (e) {
    status.value = 'failed: ' + e
  } finally { busy.value = false }
}
</script>

<template>
  <div class="h-full overflow-auto px-5 py-5 max-w-[900px] mx-auto">
    <h1 class="text-[18px] font-bold text-white m-0 mb-4">Import Library</h1>

    <div class="bg-panel border border-line rounded-lg px-4 py-3 mb-4">
      <div class="grid gap-3">
        <label class="flex flex-col gap-1">
          <span class="text-[11px] uppercase tracking-wider text-muted">Local path or GitHub URL</span>
          <input v-model="form.source" placeholder="/path/to/library or https://github.com/org/repo.git"
                 class="bg-[#2d2f34] border border-line rounded-md px-2.5 py-2 text-fg" />
        </label>
        <label class="flex flex-col gap-1">
          <span class="text-[11px] uppercase tracking-wider text-muted">Import name</span>
          <input v-model="form.name" placeholder="optional short name"
                 class="bg-[#2d2f34] border border-line rounded-md px-2.5 py-2 text-fg" />
        </label>
        <div class="flex items-center gap-3 flex-wrap">
          <button class="btn btn-primary" :disabled="busy" @click="runImport">
            {{ busy ? 'Importing...' : 'Import' }}
          </button>
          <span v-if="status" class="text-xs" :class="status.startsWith('failed') ? 'text-err' : 'text-muted'">{{ status }}</span>
        </div>
      </div>
    </div>

    <div v-if="result" class="bg-panel border border-line rounded-lg px-4 py-3">
      <div class="font-bold text-ok mb-2">Imported {{ result.name }}</div>
      <div class="text-xs text-muted break-all mb-3">{{ result.root }}</div>
      <div class="grid grid-cols-2 sm:grid-cols-3 gap-2.5 mb-3">
        <div class="border border-line rounded-md px-3 py-2">
          <div class="text-[11px] uppercase tracking-wider text-muted">Symbol libs</div>
          <div class="font-semibold">{{ result.symbols.length }}</div>
        </div>
        <div class="border border-line rounded-md px-3 py-2">
          <div class="text-[11px] uppercase tracking-wider text-muted">Footprint libs</div>
          <div class="font-semibold">{{ result.footprints.length }}</div>
        </div>
        <div class="border border-line rounded-md px-3 py-2">
          <div class="text-[11px] uppercase tracking-wider text-muted">Indexed symbols</div>
          <div class="font-semibold">{{ result.indexed_symbols }}</div>
        </div>
      </div>
      <div v-if="result.symbols.length" class="mb-3">
        <div class="text-[11px] uppercase tracking-wider text-muted mb-1">Symbols</div>
        <div class="flex flex-wrap gap-1">
          <span v-for="s in result.symbols" :key="s.path" class="badge border-line text-muted">{{ s.name }}</span>
        </div>
      </div>
      <div v-if="result.footprints.length">
        <div class="text-[11px] uppercase tracking-wider text-muted mb-1">Footprints</div>
        <div class="flex flex-wrap gap-1">
          <span v-for="f in result.footprints" :key="f.path" class="badge border-line text-muted">
            {{ f.name }} · {{ f.footprints }}
          </span>
        </div>
      </div>
    </div>
  </div>
</template>
