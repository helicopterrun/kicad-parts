<script setup>
import { ref, reactive, onMounted, computed } from 'vue'
import { useBoards } from '../stores/boards'

const emit = defineEmits(['close'])
const boards = useBoards()

const form = reactive({ product: '', boardsText: 'main-board', template: '' })
const templates = ref([])
const busy = ref(false)
const note = ref('')
const result = ref(null)

const NAME_RE = /^[a-z0-9]([a-z0-9-]*[a-z0-9])?$/
const boardList = computed(() =>
  form.boardsText.split(/[\s,]+/).map((b) => b.trim()).filter(Boolean))
const invalid = computed(() => {
  if (!NAME_RE.test(form.product)) return 'product name must be lowercase kebab-case'
  if (!boardList.value.length) return 'at least one board name is required'
  const bad = boardList.value.find((b) => !NAME_RE.test(b))
  if (bad) return `board name must be lowercase kebab-case: ${bad}`
  if (new Set(boardList.value).size !== boardList.value.length) return 'duplicate board names'
  return ''
})

onMounted(async () => {
  try {
    const d = await boards.templates()
    templates.value = d.templates
    form.template = d.default && d.templates.includes(d.default) ? d.default : (d.templates[0] || '')
  } catch (e) { note.value = 'could not load templates: ' + e }
})

async function create() {
  if (invalid.value) { note.value = invalid.value; return }
  busy.value = true; note.value = 'scaffolding + instantiating KiCad project…'; result.value = null
  try {
    result.value = await boards.scaffoldProduct({
      product: form.product, boards: boardList.value, template: form.template || null,
    })
    note.value = ''
  } catch (e) {
    note.value = 'failed: ' + e
  } finally { busy.value = false }
}
</script>

<template>
  <div class="fixed inset-0 z-40 flex items-center justify-center bg-black/60" @click.self="emit('close')">
    <div class="w-[min(560px,92vw)] max-h-[90vh] overflow-auto bg-head border border-line rounded-lg shadow-xl">
      <header class="flex items-center px-4 py-3 border-b border-line">
        <h2 class="font-bold text-[15px] m-0">New Product</h2>
        <span class="flex-1"></span>
        <button class="btn" @click="emit('close')">✕</button>
      </header>

      <!-- form -->
      <div v-if="!result" class="p-4 flex flex-col gap-3">
        <label class="flex flex-col gap-1">
          <span class="text-muted text-xs">Product name <span class="text-muted">(lowercase-kebab-case)</span></span>
          <input v-model="form.product" placeholder="e.g. wildlife-cam" autofocus
                 class="bg-[#2d2f34] border border-line rounded-md px-2 py-1.5 text-fg" />
        </label>
        <label class="flex flex-col gap-1">
          <span class="text-muted text-xs">Boards <span class="text-muted">(comma/space separated)</span></span>
          <input v-model="form.boardsText" placeholder="main-board rf-daughter"
                 class="bg-[#2d2f34] border border-line rounded-md px-2 py-1.5 text-fg" />
        </label>
        <label class="flex flex-col gap-1">
          <span class="text-muted text-xs">Starter template</span>
          <select v-model="form.template"
                  class="bg-[#2d2f34] border border-line rounded-md px-2 py-1.5 text-fg">
            <option v-for="t in templates" :key="t" :value="t">{{ t }}</option>
            <option value="">— none (tree only, no KiCad files) —</option>
          </select>
        </label>
        <p class="text-xs text-muted m-0">
          Creates a product monorepo in the workspace with a real, openable KiCad project per
          board (validated with kicad-cli). Won't overwrite an existing product.
        </p>
        <div class="flex items-center gap-3 pt-1">
          <button class="btn btn-primary" :disabled="busy || !!invalid" @click="create">
            {{ busy ? 'Creating…' : 'Create product' }}
          </button>
          <span class="text-xs" :class="note.startsWith('failed') ? 'text-err' : 'text-muted'">{{ note || invalid }}</span>
        </div>
      </div>

      <!-- result -->
      <div v-else class="p-4 flex flex-col gap-3">
        <div class="text-ok font-bold">✓ Created {{ result.product }}</div>
        <div class="text-xs text-muted break-all">{{ result.root }}</div>
        <div v-if="result.instantiated?.length" class="flex flex-col gap-1">
          <div v-for="r in result.instantiated" :key="r.board" class="border border-line rounded-md px-3 py-2">
            <div class="flex items-center gap-2">
              <span class="font-semibold">{{ r.board }}</span>
              <span class="text-muted">← {{ r.template }}</span>
              <span class="flex-1"></span>
              <span class="px-2 py-0.5 rounded-full text-xs font-bold"
                    :class="r.validated === false ? 'bg-[#3d1717] text-err'
                          : r.validated ? 'bg-[#143d28] text-ok' : 'bg-[#2d2f34] text-muted'">
                {{ r.validated === false ? 'check warnings' : r.validated ? 'validated' : 'not validated' }}
              </span>
            </div>
            <div class="text-xs text-muted mt-1">{{ r.footprint_libs?.length || 0 }} footprint libs · {{ r.files?.join(', ') }}</div>
            <div v-for="w in r.warnings" :key="w" class="text-xs text-warn mt-1">⚠ {{ w }}</div>
          </div>
        </div>
        <p class="text-xs text-muted m-0">
          Open <code>hardware/&lt;board&gt;/&lt;board&gt;.kicad_pro</code> in KiCad to start designing,
          then gate with <code>kb audit</code>.
        </p>
        <div><button class="btn btn-primary" @click="emit('close')">Done</button></div>
      </div>
    </div>
  </div>
</template>
