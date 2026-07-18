<script setup>
// Compact git sync indicator for the header. Shows the board's version + whether the
// working copy is up to date with its git remote, and offers Check (fetch) / Pull.
// `status` is network-free; Check does a fetch so "behind" reflects the real remote.
import { ref, computed, watch, onMounted } from 'vue'
import { getJSON, sendJSON, boardUrl } from '../../api'
import { useLive } from '../../stores/live'

const props = defineProps({ bid: String })
const emit = defineEmits(['pulled', 'committed'])
const live = useLive()

const st = ref(null)
const busy = ref('')      // '' | 'check' | 'pull' | 'commit'
const flash = ref('')     // transient result message
const showCommit = ref(false)
const commitMsg = ref('')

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
// A sensible default message from the changed paths — friendly names for the common
// cockpit-written files, else the changed basenames.
const _KNOWN = { 'bom_sourcing.json': 'sourcing', 'bom_alternates.json': 'alternates',
                 'working-notes.md': 'notes', 'todos.md': 'todos', 'phase.json': 'board phase' }
function defaultMsg() {
  const names = [...new Set((s.value.changed || []).map((c) => c.path.split('/').pop()))]
  if (!names.length) return 'Update from cockpit'
  const friendly = [...new Set(names.map((n) => _KNOWN[n]).filter(Boolean))]
  if (friendly.length && names.every((n) => _KNOWN[n])) return `cockpit: update ${friendly.join(', ')}`
  return `cockpit: update ${names.slice(0, 3).join(', ')}${names.length > 3 ? ` +${names.length - 3}` : ''}`
}
function openCommit() {
  if (busy.value) return
  commitMsg.value = defaultMsg()
  showCommit.value = true
}
async function commit() {
  const message = commitMsg.value.trim()
  if (!props.bid || busy.value || !message) return
  busy.value = 'commit'; flash.value = ''
  try {
    st.value = await sendJSON(boardUrl(props.bid, 'git/commit'), 'POST', { message })
    if (st.value?.committed) { flash.value = 'committed ✓'; showCommit.value = false; emit('committed') }
    else flash.value = st.value?.error || 'commit failed'
  } catch { flash.value = 'commit failed' }
  finally { busy.value = ''; setTimeout(() => (flash.value = ''), 5000) }
}
async function push() {
  if (!props.bid || busy.value) return
  busy.value = 'push'; flash.value = ''
  try {
    st.value = await sendJSON(boardUrl(props.bid, 'git/push'), 'POST', {})
    flash.value = st.value?.pushed ? 'pushed ✓' : (st.value?.error || 'push failed')
  } catch { flash.value = 'push failed' }
  finally { busy.value = ''; setTimeout(() => (flash.value = ''), 6000) }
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

// Fast-forwards local `main` from origin without checking it out, so it works even while
// this branch is dirty — the case ordinary Pull can't cover.
async function syncMain() {
  if (!props.bid || busy.value) return
  busy.value = 'main'; flash.value = ''
  try {
    const r = await sendJSON(boardUrl(props.bid, 'git/sync-main'), 'POST', {})
    st.value = r
    const br = r.main_branch || 'main'
    if (r.synced_main) {
      flash.value = r.main_commits ? `${br} +${r.main_commits}` : `${br} up to date`
      if (r.main_commits) emit('pulled')
    } else flash.value = r.error ? `${br} sync blocked` : `${br} sync failed`
  } catch { flash.value = 'sync failed' }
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
const canPush = computed(() => s.value.is_repo && s.value.ahead > 0)   // ahead>0 ⇒ has upstream
// Offered whenever we're on a side branch — unlike Pull it's dirty-safe (moves a ref only).
const canSyncMain = computed(() => s.value.is_repo && !!s.value.branch
                                   && !['main', 'master', 'HEAD'].includes(s.value.branch))
</script>

<template>
  <div v-if="badge" class="flex flex-wrap items-center gap-x-2 gap-y-1 min-w-0 max-w-full" :title="title">
    <span class="text-muted min-w-0 break-words hidden sm:inline">⎇ {{ s.branch }}
      <span class="opacity-70">· {{ s.version }}</span>
    </span>
    <span class="whitespace-nowrap font-semibold" :class="badge.cls">{{ badge.text }}</span>
    <button class="btn !py-0.5 !px-2 text-xs" :disabled="!!busy" @click="check">
      {{ busy === 'check' ? '…' : 'Check' }}
    </button>
    <button v-if="s.dirty" class="btn btn-primary !py-0.5 !px-2 text-xs" :disabled="!!busy" @click="openCommit"
            :title="`commit ${s.dirty_count} change(s) from the cockpit`">Commit</button>
    <button v-if="canPull" class="btn btn-primary !py-0.5 !px-2 text-xs" :disabled="!!busy" @click="pull">
      {{ busy === 'pull' ? 'Pulling…' : 'Pull' }}
    </button>
    <button v-if="canPush" class="btn btn-primary !py-0.5 !px-2 text-xs" :disabled="!!busy" @click="push"
            :title="`push ${s.ahead} commit(s) to ${s.upstream}`">
      {{ busy === 'push' ? 'Pushing…' : `Push ↑${s.ahead}` }}
    </button>
    <button v-if="canSyncMain" class="btn !py-0.5 !px-2 text-xs" :disabled="!!busy" @click="syncMain"
            title="fast-forward local main from origin (safe while this branch is dirty)">
      {{ busy === 'main' ? 'Syncing…' : 'Sync main' }}
    </button>
    <span v-if="flash" class="text-xs text-muted whitespace-nowrap">{{ flash }}</span>
    <!-- inline commit form (wraps to its own line) -->
    <form v-if="showCommit" class="basis-full flex gap-1.5 items-center mt-1" @submit.prevent="commit">
      <input v-model="commitMsg" placeholder="commit message" autofocus
             class="bg-[#2d2f34] border border-line rounded px-2 py-1 text-xs flex-1 min-w-[140px] max-w-[420px]" />
      <button class="btn btn-primary !py-0.5 !px-2 text-xs" type="submit" :disabled="!!busy || !commitMsg.trim()">
        {{ busy === 'commit' ? 'Committing…' : 'Commit' }}
      </button>
      <button class="btn !py-0.5 !px-2 text-xs" type="button" :disabled="!!busy" @click="showCommit = false">Cancel</button>
    </form>
  </div>
</template>
