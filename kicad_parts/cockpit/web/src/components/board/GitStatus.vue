<script setup>
// Compact git sync controls for the header. The backend still exposes precise git state,
// but the UI presents it as ordinary save/load/sync actions for non-git users.
import { ref, computed, watch, onMounted } from 'vue'
import { getJSON, sendJSON, boardUrl } from '../../api'
import { useLive } from '../../stores/live'

const props = defineProps({ bid: String, baseUrl: String })
const emit = defineEmits(['pulled', 'committed'])
const live = useLive()

const st = ref(null)
const busy = ref('')      // '' | 'check' | 'pull' | 'push' | 'commit' | 'main'
const flash = ref('')     // transient result message
const showCommit = ref(false)
const showDetails = ref(false)
const commitMsg = ref('')

function gitUrl(path) {
  return props.baseUrl ? `${props.baseUrl}/${path}` : boardUrl(props.bid, path)
}

async function load() {
  if (!props.baseUrl && !props.bid) { st.value = null; return }
  try { st.value = await getJSON(gitUrl('git')) }
  catch { st.value = null }
}
async function check() {
  if ((!props.baseUrl && !props.bid) || busy.value) return
  busy.value = 'check'; flash.value = ''
  try {
    st.value = await sendJSON(gitUrl('git/refresh'), 'POST', {})
    if (st.value?.error) flash.value = 'could not load version'
    else if (st.value?.behind) flash.value = `${st.value.behind} update${st.value.behind === 1 ? '' : 's'} available`
    else flash.value = 'latest version loaded'
  } catch { flash.value = 'could not load version' }
  finally { busy.value = ''; setTimeout(() => (flash.value = ''), 4000) }
}
// A sensible default message from the changed paths — friendly names for the common
// cockpit-written files, else the changed basenames.
const _KNOWN = { 'bom_sourcing.json': 'sourcing', 'bom_alternates.json': 'alternates',
                 'working-notes.md': 'notes', 'todos.md': 'todos', 'phase.json': 'board phase',
                 'catalog.csv': 'catalog', 'House.kicad_sym': 'symbols' }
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
  showDetails.value = true
}
async function commit() {
  const message = commitMsg.value.trim()
  if ((!props.baseUrl && !props.bid) || busy.value || !message) return
  busy.value = 'commit'; flash.value = ''
  try {
    st.value = await sendJSON(gitUrl('git/commit'), 'POST', { message })
    if (st.value?.committed) { flash.value = 'saved locally'; showCommit.value = false; emit('committed') }
    else flash.value = st.value?.error || 'save failed'
  } catch { flash.value = 'save failed' }
  finally { busy.value = ''; setTimeout(() => (flash.value = ''), 5000) }
}
async function push() {
  if ((!props.baseUrl && !props.bid) || busy.value) return
  busy.value = 'push'; flash.value = ''
  try {
    st.value = await sendJSON(gitUrl('git/push'), 'POST', {})
    flash.value = st.value?.pushed ? 'saved to GitHub' : (st.value?.error || 'GitHub save failed')
  } catch { flash.value = 'GitHub save failed' }
  finally { busy.value = ''; setTimeout(() => (flash.value = ''), 6000) }
}
async function pull() {
  if ((!props.baseUrl && !props.bid) || busy.value) return
  busy.value = 'pull'; flash.value = ''
  try {
    const r = await sendJSON(gitUrl('git/pull'), 'POST', {})
    st.value = r
    if (r.pulled) {
      flash.value = r.changed_commits ? `synced ${r.changed_commits} update${r.changed_commits === 1 ? '' : 's'}` : 'already synced'
      emit('pulled')
    } else flash.value = r.error ? 'sync blocked' : 'sync failed'
  } catch { flash.value = 'sync failed' }
  finally { busy.value = ''; setTimeout(() => (flash.value = ''), 6000) }
}

// Fast-forwards local `main` from origin without checking it out, so it works even while
// this branch is dirty — the case ordinary Pull can't cover.
async function syncMain() {
  if ((!props.baseUrl && !props.bid) || busy.value) return
  busy.value = 'main'; flash.value = ''
  try {
    const r = await sendJSON(gitUrl('git/sync-main'), 'POST', {})
    st.value = r
    const br = r.main_branch || 'main'
    if (r.synced_main) {
      flash.value = r.main_commits ? `synced ${r.main_commits} update${r.main_commits === 1 ? '' : 's'}` : 'already synced'
      if (r.main_commits) emit('pulled')
    } else flash.value = r.error ? 'sync blocked' : 'sync failed'
  } catch { flash.value = 'sync failed' }
  finally { busy.value = ''; setTimeout(() => (flash.value = ''), 6000) }
}

onMounted(load)
watch(() => [props.bid, props.baseUrl], load)
watch(() => live.pcbMtime, load)   // external commit/pull touched files → refresh local state
watch(() => live.schMtime, load)

const s = computed(() => st.value || {})
const badge = computed(() => {
  const v = s.value
  if (!v.is_repo) return null
  if (v.dirty) return { cls: 'text-warn', text: `${v.dirty_count} unsaved change${v.dirty_count === 1 ? '' : 's'}`, actionable: true }
  if (!v.upstream) return { cls: 'text-muted', text: 'not connected to GitHub' }
  if (v.behind) return { cls: 'text-info', text: `${v.behind} update${v.behind === 1 ? '' : 's'} available` }
  if (v.ahead) return { cls: 'text-ok', text: `${v.ahead} saved change${v.ahead === 1 ? '' : 's'} ready to upload` }
  return { cls: 'text-ok', text: 'saved to GitHub' }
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
const changedPreview = computed(() => (s.value.changed || []).slice(0, 8))
</script>

<template>
  <div v-if="badge" class="flex flex-wrap items-center gap-x-2 gap-y-1 min-w-0 max-w-full" :title="title">
    <button class="font-semibold whitespace-nowrap hover:underline"
            :class="badge.cls"
            :disabled="!badge.actionable"
            @click="showDetails = !showDetails">
      {{ badge.text }}
    </button>
    <button class="btn !py-0.5 !px-2 text-xs" :disabled="!!busy" @click="check">
      {{ busy === 'check' ? 'Loading...' : 'Load version' }}
    </button>
    <button v-if="s.dirty" class="btn btn-primary !py-0.5 !px-2 text-xs" :disabled="!!busy" @click="openCommit"
            :title="`save ${s.dirty_count} change(s)`">Save</button>
    <button v-else-if="canPush" class="btn btn-primary !py-0.5 !px-2 text-xs" :disabled="!!busy" @click="push"
            :title="`upload ${s.ahead} saved change(s) to ${s.upstream}`">
      {{ busy === 'push' ? 'Saving...' : 'Save to GitHub' }}
    </button>
    <button v-if="canPull" class="btn btn-primary !py-0.5 !px-2 text-xs" :disabled="!!busy" @click="pull">
      {{ busy === 'pull' ? 'Syncing...' : 'Sync from GitHub' }}
    </button>
    <button v-else-if="canSyncMain" class="btn !py-0.5 !px-2 text-xs" :disabled="!!busy" @click="syncMain"
            title="fast-forward local main from origin (safe while this branch is dirty)">
      {{ busy === 'main' ? 'Syncing...' : 'Sync from GitHub' }}
    </button>
    <span v-if="flash" class="text-xs text-muted whitespace-nowrap">{{ flash }}</span>
    <div v-if="showDetails && s.dirty" class="basis-full text-[11px] text-muted">
      <button class="underline" @click="showDetails = false">Hide changes</button>
      <span class="mx-1">·</span>
      <span>{{ s.dirty_count }} file{{ s.dirty_count === 1 ? '' : 's' }}</span>
      <span class="mx-1">·</span>
      <span>{{ s.branch }} · {{ s.version }}</span>
      <div class="mt-1 flex flex-wrap gap-1">
        <span v-for="c in changedPreview" :key="c.path" class="badge border-line text-muted">{{ c.path }}</span>
        <span v-if="s.dirty_count > changedPreview.length" class="badge border-line text-muted">+{{ s.dirty_count - changedPreview.length }} more</span>
      </div>
    </div>
    <!-- inline commit form (wraps to its own line) -->
    <form v-if="showCommit" class="basis-full flex gap-1.5 items-center mt-1" @submit.prevent="commit">
      <input v-model="commitMsg" placeholder="commit message" autofocus
             class="bg-[#2d2f34] border border-line rounded px-2 py-1 text-xs flex-1 min-w-[140px] max-w-[420px]" />
      <button class="btn btn-primary !py-0.5 !px-2 text-xs" type="submit" :disabled="!!busy || !commitMsg.trim()">
        {{ busy === 'commit' ? 'Saving...' : 'Save' }}
      </button>
      <button class="btn !py-0.5 !px-2 text-xs" type="button" :disabled="!!busy" @click="showCommit = false">Cancel</button>
    </form>
  </div>
</template>
