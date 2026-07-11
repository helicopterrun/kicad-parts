<script setup>
// Compact git sync indicator for the header. Shows the board's version + whether the
// working copy is up to date with its git remote, and offers Check (fetch) / Pull.
// `status` is network-free; Check does a fetch so "behind" reflects the real remote.
import { ref, computed, watch, onMounted } from 'vue'
import { getJSON, sendJSON, boardUrl } from '../../api'
import { useLive } from '../../stores/live'

const props = defineProps({ bid: String })
const emit = defineEmits(['pulled'])
const live = useLive()

const st = ref(null)
const busy = ref('')      // '' | 'check' | 'pull'
const flash = ref('')     // transient result message

async function load() {
  if (!props.bid) { st.value = null; return }
  try { st.value = await getJSON(boardUrl(props.bid, 'git')) }
  catch { st.value = null }
}
async function check() {
  if (!props.bid || busy.value) return
  busy.value = 'check'; flash.value = ''
  try {
    st.value = await sendJSON(boardUrl(props.bid, 'git/refresh'), 'POST', {})
    if (st.value?.error) flash.value = 'fetch failed'
    else if (st.value?.behind) flash.value = `${st.value.behind} behind`
    else flash.value = 'up to date'
  } catch { flash.value = 'fetch failed' }
  finally { busy.value = ''; setTimeout(() => (flash.value = ''), 4000) }
}
async function pull() {
  if (!props.bid || busy.value) return
  busy.value = 'pull'; flash.value = ''
  try {
    const r = await sendJSON(boardUrl(props.bid, 'git/pull'), 'POST', {})
    st.value = r
    if (r.pulled) { flash.value = `pulled ${r.changed_commits} commit${r.changed_commits === 1 ? '' : 's'}`; emit('pulled') }
    else flash.value = r.error ? 'pull blocked' : 'pull failed'
  } catch { flash.value = 'pull failed' }
  finally { busy.value = ''; setTimeout(() => (flash.value = ''), 6000) }
}

onMounted(load)
watch(() => props.bid, load)
watch(() => live.pcbMtime, load)   // external commit/pull touched files → refresh local state
watch(() => live.schMtime, load)

const s = computed(() => st.value || {})
const badge = computed(() => {
  const v = s.value
  if (!v.is_repo) return null
  if (v.dirty) return { cls: 'text-warn', text: `● ${v.dirty_count} uncommitted`, title: 'working tree has uncommitted changes' }
  if (!v.upstream) return { cls: 'text-muted', text: 'no upstream', title: 'branch has no tracking remote' }
  if (v.behind) return { cls: 'text-info', text: `↓ ${v.behind} behind`, title: `${v.behind} commit(s) behind ${v.upstream}` }
  if (v.ahead) return { cls: 'text-ok', text: `↑ ${v.ahead} ahead`, title: `${v.ahead} unpushed commit(s)` }
  return { cls: 'text-ok', text: '✓ up to date', title: `in sync with ${v.upstream}` }
})
const title = computed(() => {
  const v = s.value
  if (!v.is_repo) return ''
  return [`version ${v.version}`, `commit ${v.commit}`, v.subject, v.date,
          v.upstream ? `tracking ${v.upstream}` : 'no upstream'].filter(Boolean).join('\n')
})
const canPull = computed(() => s.value.is_repo && s.value.behind > 0 && !s.value.dirty)
</script>

<template>
  <div v-if="badge" class="flex flex-wrap items-center gap-x-2 gap-y-1 min-w-0 max-w-full" :title="title">
    <span class="text-muted min-w-0 break-words">⎇ {{ s.branch }}
      <span class="opacity-70 hidden sm:inline">· {{ s.version }}</span>
    </span>
    <span class="whitespace-nowrap font-semibold" :class="badge.cls">{{ badge.text }}</span>
    <button class="btn !py-0.5 !px-2 text-xs" :disabled="!!busy" @click="check">
      {{ busy === 'check' ? '…' : 'Check' }}
    </button>
    <button v-if="canPull" class="btn btn-primary !py-0.5 !px-2 text-xs" :disabled="!!busy" @click="pull">
      {{ busy === 'pull' ? 'Pulling…' : 'Pull' }}
    </button>
    <span v-if="flash" class="text-xs text-muted whitespace-nowrap">{{ flash }}</span>
  </div>
</template>
