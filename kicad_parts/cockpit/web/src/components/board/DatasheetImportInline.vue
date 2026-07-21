<script setup>
import { ref } from 'vue'
import { sendJSON, sendBody, boardUrl } from '../../api'

const props = defineProps({ bid: String, name: String, compact: Boolean })
const emit = defineEmits(['imported'])

const fileInput = ref(null)
const url = ref('')
const saveAs = ref('')
const busy = ref(false)
const msg = ref('')
const dragOver = ref(false)

function cleanName() {
  const raw = (saveAs.value || props.name || 'datasheet').trim()
  return raw.toLowerCase().endsWith('.pdf') ? raw : raw + '.pdf'
}

function resultText(j) {
  if (j.ingested) return `saved ${j.name} · indexed ${j.pages || 0}p`
  return `saved ${j.name}${j.ingest_error ? ' · index later' : ''}`
}

async function uploadFile(file) {
  if (!file || busy.value) return
  if (!file.name.toLowerCase().endsWith('.pdf')) { msg.value = 'select a PDF'; return }
  busy.value = true; msg.value = 'uploading...'
  try {
    const j = await sendBody(boardUrl(props.bid, `datasheet/upload?name=${encodeURIComponent(file.name)}`),
      'POST', file, file.type || 'application/pdf')
    msg.value = resultText(j)
    emit('imported', j)
  } catch (e) {
    msg.value = e.message || 'upload failed'
  } finally {
    busy.value = false
    if (fileInput.value) fileInput.value.value = ''
  }
}

async function pullUrl() {
  const u = url.value.trim()
  if (!u || busy.value) return
  busy.value = true; msg.value = 'pulling...'
  try {
    const j = await sendJSON(boardUrl(props.bid, 'datasheet/import'), 'POST',
      { url: u, name: cleanName() })
    msg.value = resultText(j)
    url.value = ''; saveAs.value = ''
    emit('imported', j)
  } catch (e) {
    msg.value = e.message || 'pull failed'
  } finally {
    busy.value = false
  }
}

function onDrop(e) {
  dragOver.value = false
  const file = [...(e.dataTransfer?.files || [])].find((f) => f.name.toLowerCase().endsWith('.pdf'))
  uploadFile(file)
}
</script>

<template>
  <div class="mt-2 rounded-md border border-dashed border-line bg-[#11141a] p-2"
       :class="dragOver ? 'outline outline-2 outline-info outline-offset-[-3px]' : ''"
       @dragover.prevent="dragOver = true" @dragleave="dragOver = false" @drop.prevent="onDrop">
    <div class="flex gap-1.5 items-center flex-wrap">
      <input ref="fileInput" type="file" accept="application/pdf" class="hidden"
             @change="uploadFile($event.target.files?.[0])" />
      <button class="chip border-info text-[#cfe0e5]" :disabled="busy" @click="fileInput?.click()">Upload PDF</button>
      <span class="text-muted text-[11px]">or drop PDF</span>
    </div>
    <div class="mt-2 flex gap-1.5 items-center flex-wrap">
      <input v-model="url" type="url" placeholder="https://... datasheet PDF"
             class="bg-[#2d2f34] border border-line rounded-md px-2 py-1 text-xs min-w-[190px] flex-1" />
      <input v-model="saveAs" :placeholder="cleanName()"
             class="bg-[#2d2f34] border border-line rounded-md px-2 py-1 text-xs w-[130px]" />
      <button class="chip" :disabled="busy || !url.trim()" @click="pullUrl">Pull URL</button>
    </div>
    <div v-if="msg" class="mt-1 text-[11px]"
         :class="/failed|select|required|invalid|download|pull/i.test(msg) ? 'text-warn' : 'text-muted'">
      {{ msg }}
    </div>
  </div>
</template>
