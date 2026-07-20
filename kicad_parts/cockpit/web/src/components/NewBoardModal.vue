<script setup>
import { computed, reactive, ref, onMounted } from 'vue'
import { useBoards } from '../stores/boards'

const emit = defineEmits(['close'])
const boards = useBoards()

const form = reactive({ productId: '', board: '', template: '' })
const templates = ref([])
const busy = ref(false)
const note = ref('')
const result = ref(null)

const NAME_RE = /^[a-z0-9]([a-z0-9-]*[a-z0-9])?$/
const invalid = computed(() => {
  if (!form.productId) return 'choose a product'
  if (!NAME_RE.test(form.board)) return 'board name must be lowercase kebab-case'
  return ''
})

onMounted(async () => {
  if (!boards.boards.length) await boards.load()
  form.productId = boards.products.find((p) => p.key === boards.activeProductKey)?.firstId || boards.products[0]?.firstId || ''
  try {
    const d = await boards.templates()
    templates.value = d.templates
    form.template = d.default && d.templates.includes(d.default) ? d.default : (d.templates[0] || '')
  } catch (e) { note.value = 'could not load templates: ' + e }
})

async function create() {
  if (invalid.value) { note.value = invalid.value; return }
  busy.value = true; note.value = 'creating board...'; result.value = null
  try {
    result.value = await boards.addBoardToProduct({
      productId: form.productId, board: form.board, template: form.template || null,
    })
    note.value = ''
  } catch (e) {
    note.value = 'failed: ' + e
  } finally { busy.value = false }
}
</script>

<template>
  <div class="fixed inset-0 z-40 flex items-center justify-center bg-black/60 px-3" @click.self="emit('close')">
    <div class="w-[min(560px,92vw)] max-h-[90vh] overflow-auto bg-head border border-line rounded-lg shadow-xl">
      <header class="flex items-center px-4 py-3 border-b border-line">
        <h2 class="font-bold text-[15px] m-0">New Board</h2>
        <span class="flex-1"></span>
        <button class="btn" aria-label="Close" @click="emit('close')">x</button>
      </header>

      <div v-if="!result" class="p-4 flex flex-col gap-3">
        <label class="flex flex-col gap-1">
          <span class="text-muted text-xs">Product</span>
          <select v-model="form.productId"
                  class="bg-[#2d2f34] border border-line rounded-md px-2 py-1.5 text-fg">
            <option v-for="p in boards.products" :key="p.key" :value="p.firstId">{{ p.name }}</option>
          </select>
        </label>
        <label class="flex flex-col gap-1">
          <span class="text-muted text-xs">Board name <span class="text-muted">(lowercase-kebab-case)</span></span>
          <input v-model="form.board" placeholder="e.g. sensor-board" autofocus
                 class="bg-[#2d2f34] border border-line rounded-md px-2 py-1.5 text-fg" />
        </label>
        <label class="flex flex-col gap-1">
          <span class="text-muted text-xs">Starter template</span>
          <select v-model="form.template"
                  class="bg-[#2d2f34] border border-line rounded-md px-2 py-1.5 text-fg">
            <option v-for="t in templates" :key="t" :value="t">{{ t }}</option>
            <option value="">none</option>
          </select>
        </label>
        <div class="flex items-center gap-3 pt-1 flex-wrap">
          <button class="btn btn-primary" :disabled="busy || !!invalid" @click="create">
            {{ busy ? 'Creating...' : 'Create board' }}
          </button>
          <span class="text-xs" :class="note.startsWith('failed') ? 'text-err' : 'text-muted'">{{ note || invalid }}</span>
        </div>
      </div>

      <div v-else class="p-4 flex flex-col gap-3">
        <div class="text-ok font-bold">Created {{ result.board }}</div>
        <div class="text-xs text-muted break-all">{{ result.root }}</div>
        <div v-if="result.instantiated" class="border border-line rounded-md px-3 py-2">
          <div class="font-semibold">{{ result.instantiated.template }}</div>
          <div class="text-xs text-muted mt-1">{{ result.instantiated.files?.join(', ') }}</div>
          <div v-for="w in result.instantiated.warnings" :key="w" class="text-xs text-warn mt-1">{{ w }}</div>
        </div>
        <div><button class="btn btn-primary" @click="emit('close')">Done</button></div>
      </div>
    </div>
  </div>
</template>
