<script setup>
// Grouped board-tab navigation. Desktop (≥md): a row of grouped dropdowns —
// single-item groups collapse to a plain button; multi-item groups open a menu.
// Mobile (<md): a hamburger that opens a full-height grouped drawer. Both drive the
// same v-model tab key, so the header PASS/FAIL chip and Parts→Datasheet deep-link
// (which set the tab directly) stay in sync.
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'

const props = defineProps({
  modelValue: String,                       // active tab key
  tabs: { type: Array, default: () => [] }, // [{ key, label }] (the App TABS array)
  docTabs: { type: Array, default: () => [] }, // [{ id, title }] dynamic per board
})
const emit = defineEmits(['update:modelValue'])

// Which tab keys live under which group. Reference also absorbs the dynamic doc tabs.
const GROUPS = [
  { label: 'Overview', keys: ['overview'] },
  { label: 'Design', keys: ['schematic', 'pcb2d', 'pcb3d'] },
  { label: 'Verify', keys: ['audit', 'review', 'diff'] },
  { label: 'Sourcing', keys: ['parts', 'bom', 'jlcbasic'] },
  { label: 'Reference', keys: ['datasheets', 'notes'], docs: true },
  { label: 'Ship', keys: ['stage', 'release'] },
]

const labelOf = (key) =>
  props.tabs.find((t) => t.key === key)?.label ||
  props.docTabs.find((d) => d.id === key)?.title || key

const groups = computed(() =>
  GROUPS.map((g) => {
    let items = g.keys.map((k) => ({ key: k, label: labelOf(k) }))
    if (g.docs) items = items.concat(props.docTabs.map((d) => ({ key: d.id, label: d.title })))
    return { label: g.label, items }
  }),
)

const activeGroup = computed(
  () => groups.value.find((g) => g.items.some((i) => i.key === props.modelValue))?.label,
)

const openGroup = ref(null)   // desktop: label of the open dropdown, or null
const drawerOpen = defineModel('drawerOpen', { default: false })  // mobile drawer (App owns the ☰)

function select(key) {
  emit('update:modelValue', key)
  openGroup.value = null
  drawerOpen.value = false
}
function toggle(label) {
  openGroup.value = openGroup.value === label ? null : label
}
// A group's header is noise when its only item already carries the same name (Overview).
const showHeader = (g) => g.items.length > 1 || g.items[0]?.label !== g.label

// Close the desktop dropdown on outside-click / Escape.
function onDocClick(e) {
  if (!e.target.closest?.('[data-boardnav]')) openGroup.value = null
}
function onKey(e) {
  if (e.key === 'Escape') { openGroup.value = null; drawerOpen.value = false }
}
onMounted(() => {
  document.addEventListener('click', onDocClick)
  document.addEventListener('keydown', onKey)
})
onBeforeUnmount(() => {
  document.removeEventListener('click', onDocClick)
  document.removeEventListener('keydown', onKey)
})
</script>

<template>
  <!-- DESKTOP only: grouped dropdown row. On mobile the whole nav lives in the drawer,
       which App opens via the header ☰ (v-model:drawerOpen), so this bar is hidden. -->
  <div data-boardnav class="hidden md:block bg-[#101113] border-b border-line">
    <!-- no overflow-x — it would clip the open dropdowns (overflow-x:auto forces overflow-y:auto) -->
    <nav class="flex items-stretch px-2 flex-wrap">
      <template v-for="g in groups" :key="g.label">
        <!-- single-item group → direct button -->
        <button
          v-if="g.items.length === 1"
          @click="select(g.items[0].key)"
          class="px-3.5 py-2 font-semibold whitespace-nowrap border-b-2"
          :class="modelValue === g.items[0].key
            ? 'text-fg border-info'
            : 'text-muted border-transparent hover:text-fg'"
        >
          {{ g.items[0].label }}
        </button>
        <!-- multi-item group → dropdown -->
        <div v-else class="relative">
          <button
            @click.stop="toggle(g.label)"
            class="px-3.5 py-2 font-semibold whitespace-nowrap border-b-2 flex items-center gap-1"
            :class="activeGroup === g.label
              ? 'text-fg border-info'
              : 'text-muted border-transparent hover:text-fg'"
          >
            {{ g.label }}
            <span class="text-[10px] opacity-70" :class="{ 'rotate-180': openGroup === g.label }">▾</span>
          </button>
          <div
            v-if="openGroup === g.label"
            class="absolute left-0 top-full z-30 min-w-[10rem] bg-panel border border-line rounded-b-md shadow-lg py-1"
          >
            <button
              v-for="it in g.items"
              :key="it.key"
              @click="select(it.key)"
              class="block w-full text-left px-3 py-2 whitespace-nowrap"
              :class="modelValue === it.key
                ? 'text-fg bg-[#1e2a38]'
                : 'text-muted hover:text-fg hover:bg-[#1b1c1f]'"
            >
              {{ it.label }}
            </button>
          </div>
        </div>
      </template>
    </nav>
  </div>

  <!-- MOBILE drawer -->
  <teleport to="body">
    <div v-if="drawerOpen" class="fixed inset-0 z-40 md:hidden">
      <div class="absolute inset-0 bg-black/50" @click="drawerOpen = false"></div>
      <div
        class="absolute left-0 top-0 h-full w-72 max-w-[80%] bg-panel border-r border-line overflow-y-auto py-2 shadow-xl"
      >
        <div class="flex items-center justify-between px-4 py-2 mb-1">
          <span class="font-bold text-fg">Navigate</span>
          <button @click="drawerOpen = false" class="text-muted text-lg leading-none px-2" aria-label="Close">✕</button>
        </div>
        <!-- board working-set: section toggle, board picker, git sync, audit status -->
        <div v-if="$slots['drawer-top']" class="px-3 pb-3 mb-1 border-b border-line">
          <slot name="drawer-top" />
        </div>
        <div v-for="g in groups" :key="g.label" class="mb-1">
          <div v-if="showHeader(g)" class="px-4 py-1.5 text-[11px] uppercase tracking-wide text-muted">
            {{ g.label }}
          </div>
          <button
            v-for="it in g.items"
            :key="it.key"
            @click="select(it.key)"
            class="block w-full text-left px-5 py-3 text-[15px] border-l-2"
            :class="modelValue === it.key
              ? 'text-fg bg-[#1e2a38] border-info'
              : 'text-fg/90 hover:bg-[#1b1c1f] border-transparent'"
          >
            {{ it.label }}
          </button>
        </div>
      </div>
    </div>
  </teleport>
</template>
