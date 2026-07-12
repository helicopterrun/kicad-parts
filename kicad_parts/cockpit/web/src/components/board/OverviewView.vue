<script setup>
import { ref, computed, watch, inject, onMounted, onActivated } from 'vue'
import { getJSON, sendJSON, boardUrl } from '../../api'
import { useAudit } from '../../stores/audit'
import { useLive } from '../../stores/live'

const props = defineProps({ bid: String })
const audit = useAudit()
const live = useLive()
const nav = inject('nav', null)

const ov = ref(null)
const err = ref('')
const todos = ref([])
const newTodo = ref('')

async function load() {
  if (!props.bid) return
  try { ov.value = await getJSON(boardUrl(props.bid, 'overview')); err.value = '' }
  catch (e) { err.value = String(e) }
}
async function loadTodos() {
  if (!props.bid) return
  try { todos.value = (await getJSON(boardUrl(props.bid, 'todos'))).todos } catch { /* none */ }
}
onMounted(() => { load(); loadTodos() })
onActivated(() => { load(); loadTodos() })          // KeepAlive: refresh when re-shown
watch(() => props.bid, () => { load(); loadTodos() })
watch(() => audit.data, load)                        // verdict changed → refresh header
watch(() => live.pcbMtime, load)

// ── lifecycle phase ──
const phase = computed(() => ov.value?.phase)
async function setPhase(key) {
  const target = phase.value?.override === key ? null : key   // re-click a pin → back to auto
  try { ov.value.phase = await sendJSON(boardUrl(props.bid, 'phase'), 'PUT', { phase: target }) }
  catch (e) { err.value = String(e) }
}
async function resetPhase() {
  try { ov.value.phase = await sendJSON(boardUrl(props.bid, 'phase'), 'PUT', { phase: null }) }
  catch (e) { err.value = String(e) }
}

// ── summary cards ──
const cards = computed(() => {
  const o = ov.value
  if (!o) return []
  const v = o.verdict || {}
  const tail = audit.stale ? ' · stale' : ''
  const verdict = audit.running ? { text: 'auditing…', tone: 'muted' }
    : !v.ran ? { text: 'not run', tone: 'muted' }
      : v.pass ? { text: `PASS · ${v.warn_checks || 0}w${tail}`, tone: audit.stale ? 'muted' : 'ok' }
        : { text: `FAIL · ${v.err_checks}e / ${v.warn_checks || 0}w${tail}`, tone: audit.stale ? 'muted' : 'err' }
  const d = o.designators || {}
  return [
    { label: 'Audit', value: verdict.text, tone: verdict.tone },
    { label: 'Stackup', value: o.stackup || '—' },
    { label: 'Designators', value: `${d.placed} / ${d.reserved}`, sub: 'placed / reserved' },
    { label: 'Nets (contract)', value: o.nets ?? '—' },
    { label: 'Approved parts', value: o.approved_parts ?? '—',
      sub: o.has_bom ? `BOM: ${o.parts}` : 'no BOM yet' },
    { label: 'Artifacts',
      value: [['sch', o.has_sch], ['pcb', o.has_pcb], ['bom', o.has_bom], ['fab', o.fab_config]]
        .map(([k, on]) => (on ? k : '·' + k)).join(' '),
      mono: true },
  ]
})
const toneClass = { ok: 'text-ok', err: 'text-err', warn: 'text-warn', muted: 'text-muted' }

// ── open-todo mini panel ──
const openTodos = computed(() => todos.value.filter((t) => !t.done))
const doneCount = computed(() => todos.value.length - openTodos.value.length)
async function addTodo() {
  const t = newTodo.value.trim(); if (!t) return
  try { todos.value = (await sendJSON(boardUrl(props.bid, 'todos'), 'POST', { text: t })).todos; newTodo.value = '' }
  catch (e) { err.value = String(e) }
}
async function toggle(t) {
  try { todos.value = (await sendJSON(boardUrl(props.bid, `todos/${t.id}`), 'PATCH', { done: !t.done })).todos }
  catch (e) { err.value = String(e) }
}
</script>

<template>
  <div class="h-full overflow-auto px-5 py-5 max-w-[1100px] mx-auto">
    <div v-if="err" class="text-err mb-3">{{ err }}</div>
    <template v-if="ov">
      <!-- header -->
      <h1 class="text-[18px] font-bold text-white m-0">{{ ov.title }}</h1>
      <p v-if="ov.product" class="text-muted mt-1 mb-4 leading-snug">{{ ov.product }}</p>

      <!-- lifecycle phase strip -->
      <div class="bg-panel border border-line rounded-lg px-4 py-3 mb-4">
        <div class="flex items-center justify-between mb-2">
          <span class="text-xs uppercase tracking-wider text-muted">Lifecycle</span>
          <span v-if="phase?.override" class="text-[11px] text-warn">
            pinned · <button class="underline" @click="resetPhase">auto-track</button>
          </span>
          <span v-else class="text-[11px] text-muted">auto-tracked · click a stage to pin</span>
        </div>
        <div class="flex items-center gap-1 flex-wrap">
          <template v-for="(s, i) in phase?.steps || []" :key="s.key">
            <button @click="setPhase(s.key)" :title="s.done ? 'done' : 'not yet'"
                    class="px-3 py-1.5 rounded-md border text-xs font-semibold transition-colors"
                    :class="s.current ? 'border-info bg-[#1e2a38] text-white'
                            : s.done ? 'border-line text-ok hover:border-info'
                            : 'border-line text-muted hover:text-fg hover:border-info'">
              <span v-if="s.done" class="mr-0.5">✓</span>{{ s.label }}
            </button>
            <span v-if="i < (phase?.steps.length || 0) - 1" class="text-muted px-0.5">→</span>
          </template>
        </div>
      </div>

      <!-- summary cards -->
      <div class="grid grid-cols-2 sm:grid-cols-3 gap-2.5 mb-4">
        <div v-for="c in cards" :key="c.label" class="bg-panel border border-line rounded-lg px-3.5 py-2.5">
          <div class="text-[11px] uppercase tracking-wider text-muted mb-1">{{ c.label }}</div>
          <div class="text-[15px] font-semibold" :class="[toneClass[c.tone] || 'text-fg', c.mono ? 'font-mono text-[13px]' : '']">
            {{ c.value }}
          </div>
          <div v-if="c.sub" class="text-[11px] text-muted mt-0.5">{{ c.sub }}</div>
        </div>
      </div>

      <!-- per-block designator budget -->
      <div v-if="Object.keys(ov.designators.blocks || {}).length" class="mb-4">
        <div class="text-[11px] uppercase tracking-wider text-muted mb-1.5">Designator budget by block</div>
        <div class="flex flex-wrap gap-1.5">
          <span v-for="(n, b) in ov.designators.blocks" :key="b"
                class="bg-[#2d2f34] border border-line rounded-full px-2.5 py-1 text-xs">
            {{ b }} <span class="text-muted">· {{ n }}</span>
          </span>
        </div>
      </div>

      <!-- open todos -->
      <div class="bg-panel border border-line rounded-lg px-4 py-3">
        <div class="flex items-center justify-between mb-2">
          <span class="text-xs uppercase tracking-wider text-muted">
            Open TODOs <span v-if="openTodos.length" class="text-fg">· {{ openTodos.length }}</span>
            <span v-if="doneCount" class="text-muted normal-case"> ({{ doneCount }} done)</span>
          </span>
          <button v-if="nav" class="text-[11px] text-info underline" @click="nav.goTab('notes')">notes & all todos →</button>
        </div>
        <div v-for="t in openTodos" :key="t.id" class="flex items-start gap-2 py-1 border-t border-line first:border-0">
          <input type="checkbox" :checked="t.done" @change="toggle(t)" class="mt-1 cursor-pointer" />
          <span>{{ t.text }}</span>
        </div>
        <div v-if="!openTodos.length" class="text-muted py-1 text-xs">Nothing open. Nice.</div>
        <form class="flex gap-2 mt-2" @submit.prevent="addTodo">
          <input v-model="newTodo" placeholder="add a todo…"
                 class="flex-1 bg-[#2d2f34] border border-line rounded-md px-2.5 py-1.5 text-fg" />
          <button class="btn" type="submit">Add</button>
        </form>
      </div>
    </template>
    <div v-else-if="!err" class="text-muted">loading…</div>
  </div>
</template>
