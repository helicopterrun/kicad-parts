<script setup>
import { reactive, ref } from 'vue'
import { useBoards } from '../stores/boards'

const emit = defineEmits(['close'])
const boards = useBoards()

const form = reactive({ url: '', name: '' })
const busy = ref(false)
const note = ref('')
const result = ref(null)

async function add() {
  const url = form.url.trim()
  if (!url) { note.value = 'GitHub URL is required'; return }
  busy.value = true; note.value = 'cloning product...'; result.value = null
  try {
    result.value = await boards.addProductFromGithub({ url, name: form.name.trim() })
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
        <h2 class="font-bold text-[15px] m-0">Add Product from GitHub</h2>
        <span class="flex-1"></span>
        <button class="btn" aria-label="Close" @click="emit('close')">x</button>
      </header>

      <div v-if="!result" class="p-4 flex flex-col gap-3">
        <label class="flex flex-col gap-1">
          <span class="text-muted text-xs">GitHub URL</span>
          <input v-model="form.url" placeholder="https://github.com/org/product.git" autofocus
                 class="bg-[#2d2f34] border border-line rounded-md px-2 py-1.5 text-fg" />
        </label>
        <label class="flex flex-col gap-1">
          <span class="text-muted text-xs">Folder name <span class="text-muted">(optional)</span></span>
          <input v-model="form.name" placeholder="lowercase-kebab-case"
                 class="bg-[#2d2f34] border border-line rounded-md px-2 py-1.5 text-fg" />
        </label>
        <div class="flex items-center gap-3 pt-1 flex-wrap">
          <button class="btn btn-primary" :disabled="busy" @click="add">
            {{ busy ? 'Cloning...' : 'Add product' }}
          </button>
          <span class="text-xs" :class="note.startsWith('failed') ? 'text-err' : 'text-muted'">{{ note }}</span>
        </div>
      </div>

      <div v-else class="p-4 flex flex-col gap-3">
        <div class="text-ok font-bold">Added {{ result.product?.title }}</div>
        <div class="text-xs text-muted break-all">{{ result.root }}</div>
        <div><button class="btn btn-primary" @click="emit('close')">Done</button></div>
      </div>
    </div>
  </div>
</template>
