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

const canSubmit = computed(() => title.value.trim().length > 0 && !busy.value)

async function submit() {
  if (!canSubmit.value) return
  busy.value = true
  status.value = ''
  try {
    const res = await sendJSON('/api/feedback', 'POST', {
      kind: kind.value,
      title: title.value,
      details: details.value,
      board: props.board?.title || '',
      tab: props.section === 'board' ? props.tab : 'library',
      context: props.section,
      url: window.location.href,
      user_agent: navigator.userAgent,
    })
    status.value = `Saved to ${res.path}`
    title.value = ''
    details.value = ''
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

        <div class="flex items-center gap-2 flex-wrap">
          <button class="btn btn-primary" type="submit" :disabled="!canSubmit">
            {{ busy ? 'Saving...' : 'Save report' }}
          </button>
          <button class="btn" type="button" @click="emit('close')">Close</button>
          <span v-if="status" class="text-xs" :class="status.startsWith('Saved') ? 'text-ok' : 'text-warn'">
            {{ status }}
          </span>
        </div>
      </form>
    </div>
  </div>
</template>
