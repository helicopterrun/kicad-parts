<script setup>
import { ref, computed, watch, onMounted, onActivated, onBeforeUnmount } from 'vue'
import { getJSON, sendJSON, boardUrl } from '../../api'

const props = defineProps({ bid: String })

const notes = ref('')
const todos = ref([])
const newTodo = ref('')
const status = ref('')          // notes autosave indicator
const editingId = ref(null)
const editText = ref('')
let timer = null

async function load() {
  if (!props.bid) return
  try {
    notes.value = (await getJSON(boardUrl(props.bid, 'notes'))).text
    todos.value = (await getJSON(boardUrl(props.bid, 'todos'))).todos
    status.value = ''
  } catch (e) { status.value = String(e) }
}
onMounted(load)
onActivated(load)
watch(() => props.bid, load)
onBeforeUnmount(() => { clearTimeout(timer); if (status.value === 'editing…') saveNotes() })

// ── notes: debounced autosave ──
function onInput() { status.value = 'editing…'; clearTimeout(timer); timer = setTimeout(saveNotes, 700) }
async function saveNotes() {
  status.value = 'saving…'
  try { await sendJSON(boardUrl(props.bid, 'notes'), 'PUT', { text: notes.value }); status.value = 'saved ✓' }
  catch (e) { status.value = 'save failed: ' + e }
}

// ── todos ──
const openTodos = computed(() => todos.value.filter((t) => !t.done))
const doneTodos = computed(() => todos.value.filter((t) => t.done))
async function mut(p, method, body) {
  try { todos.value = (await sendJSON(boardUrl(props.bid, p), method, body)).todos } catch (e) { status.value = String(e) }
}
async function addTodo() { const t = newTodo.value.trim(); if (!t) return; await mut('todos', 'POST', { text: t }); newTodo.value = '' }
const toggle = (t) => mut(`todos/${t.id}`, 'PATCH', { done: !t.done })
const del = (t) => mut(`todos/${t.id}`, 'DELETE')
function startEdit(t) { editingId.value = t.id; editText.value = t.text }
async function commitEdit(t) {
  const v = editText.value.trim(); editingId.value = null
  if (v && v !== t.text) await mut(`todos/${t.id}`, 'PATCH', { text: v })
}
</script>

<template>
  <div class="h-full overflow-hidden grid grid-rows-1 md:grid-cols-2 gap-0">
    <!-- notes -->
    <section class="flex flex-col min-h-0 border-r border-line">
      <div class="flex items-center gap-2 px-4 py-2 border-b border-line">
        <span class="text-xs uppercase tracking-wider text-muted">Working notes</span>
        <span class="text-[11px] text-muted ml-auto">{{ status }}</span>
      </div>
      <textarea v-model="notes" @input="onInput" spellcheck="false"
                placeholder="Freeform working notes — autosaved to .cockpit/working-notes.md (committed with the board)."
                class="flex-1 min-h-0 resize-none bg-bg text-fg font-mono text-[13px] leading-relaxed px-4 py-3 outline-none"></textarea>
    </section>

    <!-- todos -->
    <section class="flex flex-col min-h-0">
      <div class="flex items-center gap-2 px-4 py-2 border-b border-line">
        <span class="text-xs uppercase tracking-wider text-muted">TODOs</span>
        <span class="text-[11px] text-muted ml-auto">{{ openTodos.length }} open · {{ doneTodos.length }} done</span>
      </div>
      <div class="flex-1 min-h-0 overflow-auto px-4 py-3">
        <form class="flex gap-2 mb-3" @submit.prevent="addTodo">
          <input v-model="newTodo" placeholder="add a todo…"
                 class="flex-1 bg-[#2d2f34] border border-line rounded-md px-2.5 py-1.5 text-fg" />
          <button class="btn" type="submit">Add</button>
        </form>

        <div v-for="t in openTodos" :key="t.id" class="group flex items-start gap-2 py-1.5 border-t border-line">
          <input type="checkbox" :checked="t.done" @change="toggle(t)" class="mt-1 cursor-pointer" />
          <input v-if="editingId === t.id" v-model="editText" @blur="commitEdit(t)" @keyup.enter="commitEdit(t)"
                 @keyup.esc="editingId = null" class="flex-1 bg-[#2d2f34] border border-line rounded px-2 py-0.5 text-fg" v-focus />
          <span v-else class="flex-1 cursor-text" @click="startEdit(t)">{{ t.text }}</span>
          <button class="text-muted opacity-0 group-hover:opacity-100 hover:text-err px-1" title="delete" @click="del(t)">✕</button>
        </div>
        <div v-if="!openTodos.length" class="text-muted py-2 text-xs">No open todos.</div>

        <template v-if="doneTodos.length">
          <div class="text-[11px] uppercase tracking-wider text-muted mt-4 mb-1">Done</div>
          <div v-for="t in doneTodos" :key="t.id" class="group flex items-start gap-2 py-1 border-t border-line">
            <input type="checkbox" :checked="t.done" @change="toggle(t)" class="mt-1 cursor-pointer" />
            <span class="flex-1 line-through text-muted">{{ t.text }}</span>
            <button class="text-muted opacity-0 group-hover:opacity-100 hover:text-err px-1" title="delete" @click="del(t)">✕</button>
          </div>
        </template>
      </div>
    </section>
  </div>
</template>
