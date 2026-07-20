<script setup>
import { computed, ref } from 'vue'
import { sendJSON } from '../api'

const props = defineProps({
  board: { type: Object, default: null },
  section: { type: String, default: '' },
  tab: { type: String, default: '' },
})
const emit = defineEmits(['close'])

const kind = ref('bug')
const title = ref('')
const details = ref('')
const status = ref('')
const busy = ref(false)
const files = ref([])

const MAX_FILES = 5
const MAX_FILE_BYTES = 8 * 1024 * 1024
const invalid = computed(() => {
  if (!title.value.trim()) return 'title is required'
  if (files.value.length > MAX_FILES) return `attach ${MAX_FILES} files or fewer`
  const tooLarge = files.value.find((f) => f.size > MAX_FILE_BYTES)
  if (tooLarge) return `${tooLarge.name} is larger than 8 MiB`
  return ''
})
const canSubmit = computed(() => !invalid.value && !busy.value)

function onFiles(e) {
  files.value = Array.from(e.target.files || [])
}

function fmtSize(bytes) {
  if (bytes > 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(1)} MiB`
  if (bytes > 1024) return `${Math.ceil(bytes / 1024)} KiB`
  return `${bytes} B`
}

function fileData(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve({
      name: file.name,
      type: file.type,
      size: file.size,
      data_url: reader.result,
    })
    reader.onerror = () => reject(reader.error || new Error(`could not read ${file.name}`))
    reader.readAsDataURL(file)
  })
}

async function submit() {
  if (!canSubmit.value) return
  busy.value = true
  status.value = ''
  try {
    const attachments = await Promise.all(files.value.map(fileData))
    const res = await sendJSON('/api/feedback', 'POST', {
      kind: kind.value,
      title: title.value,
      details: details.value,
      attachments,
      board: props.board?.title || '',
      tab: props.section === 'board' ? props.tab : 'library',
      context: props.section,
      url: window.location.href,
      user_agent: navigator.userAgent,
    })
    status.value = `Saved to ${res.path}`
    title.value = ''
    details.value = ''
    files.value = []
  } catch (e) {
    status.value = String(e)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="fixed inset-0 z-50 flex items-center justify-center bg-black/60 px-3" @click.self="emit('close')">
    <div class="w-[min(560px,94vw)] bg-head border border-line rounded-lg shadow-xl">
      <header class="flex items-center px-4 py-3 border-b border-line">
        <h2 class="font-bold text-[15px] m-0">Report</h2>
        <span class="flex-1"></span>
        <button class="btn" aria-label="Close report dialog" @click="emit('close')">x</button>
      </header>

      <form class="p-4 flex flex-col gap-3" @submit.prevent="submit">
        <div class="flex rounded-md overflow-hidden border border-line self-start">
          <button type="button" class="px-3 py-1.5"
                  :class="kind === 'bug' ? 'bg-[#1e2a38] text-white' : 'text-muted'"
                  @click="kind = 'bug'">Bug</button>
          <button type="button" class="px-3 py-1.5"
                  :class="kind === 'feature' ? 'bg-[#1e2a38] text-white' : 'text-muted'"
                  @click="kind = 'feature'">Feature</button>
        </div>

        <label class="flex flex-col gap-1">
          <span class="text-[11px] uppercase tracking-wider text-muted">Title</span>
          <input v-model="title" maxlength="160" required autofocus
                 class="bg-panel border border-line rounded-md px-2.5 py-2 text-fg"
                 placeholder="short summary" />
        </label>

        <label class="flex flex-col gap-1">
          <span class="text-[11px] uppercase tracking-wider text-muted">Details</span>
          <textarea v-model="details" rows="7" maxlength="4000"
                    class="bg-panel border border-line rounded-md px-2.5 py-2 text-fg resize-y"
                    placeholder="what happened, what you expected, or why this would help"></textarea>
        </label>

        <label class="flex flex-col gap-1">
          <span class="text-[11px] uppercase tracking-wider text-muted">Attachments</span>
          <input type="file" multiple accept="image/*,.pdf,.txt,.log,.csv,.json,.zip"
                 class="bg-panel border border-line rounded-md px-2.5 py-2 text-fg"
                 @change="onFiles" />
        </label>
        <div v-if="files.length" class="flex flex-wrap gap-1.5 text-xs">
          <span v-for="f in files" :key="f.name + f.size"
                class="badge"
                :class="f.size > MAX_FILE_BYTES ? 'border-warn text-warn' : 'border-line text-muted'">
            {{ f.name }} · {{ fmtSize(f.size) }}
          </span>
        </div>

        <div class="flex items-center gap-2 flex-wrap">
          <button class="btn btn-primary" type="submit" :disabled="!canSubmit">
            {{ busy ? 'Saving...' : 'Save report' }}
          </button>
          <button class="btn" type="button" @click="emit('close')">Close</button>
          <span v-if="status" class="text-xs" :class="status.startsWith('Saved') ? 'text-ok' : 'text-warn'">
            {{ status }}
          </span>
          <span v-else-if="invalid" class="text-xs text-muted">{{ invalid }}</span>
        </div>
      </form>
    </div>
  </div>
</template>
