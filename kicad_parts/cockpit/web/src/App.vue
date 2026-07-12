<script setup>
import { ref, computed, watch, provide, onMounted } from 'vue'
import { useBoards } from './stores/boards'
import { useAudit } from './stores/audit'
import { useLive } from './stores/live'
import { getJSON, boardUrl } from './api'

import OverviewView from './components/board/OverviewView.vue'
import AuditView from './components/board/AuditView.vue'
import SchematicView from './components/board/SchematicView.vue'
import Pcb2dView from './components/board/Pcb2dView.vue'
import Pcb3dView from './components/board/Pcb3dView.vue'
import PartsView from './components/board/PartsView.vue'
import BomView from './components/board/BomView.vue'
import DatasheetsView from './components/board/DatasheetsView.vue'
import NotesView from './components/board/NotesView.vue'
import DocView from './components/board/DocView.vue'
import LibraryView from './components/library/LibraryView.vue'
import BoardNav from './components/board/BoardNav.vue'
import GitStatus from './components/board/GitStatus.vue'
import NewProductModal from './components/NewProductModal.vue'

const section = ref('board')   // 'board' | 'library'
const showNewProduct = ref(false)
const boardMenu = ref(false)   // mobile: board picker + git behind a menu
const boards = useBoards()
const audit = useAudit()
const live = useLive()

const TABS = [
  { key: 'overview', label: 'Overview', comp: OverviewView },
  { key: 'audit', label: 'Audit', comp: AuditView },
  { key: 'schematic', label: 'Schematic', comp: SchematicView },
  { key: 'pcb2d', label: 'PCB 2D', comp: Pcb2dView },
  { key: 'pcb3d', label: 'PCB 3D', comp: Pcb3dView },
  { key: 'parts', label: 'Parts', comp: PartsView },
  { key: 'bom', label: 'BOM', comp: BomView },
  { key: 'datasheets', label: 'Datasheets', comp: DatasheetsView },
  { key: 'notes', label: 'Notes', comp: NotesView },
]
const tab = ref('overview')
const docTabs = ref([])   // [{ id, title, kind: 'md'|'html', ref }]

// Parts → Datasheets deep-link: PartsView calls openDatasheet, DatasheetsView watches dsRequest.
const dsRequest = ref(null)
function openDatasheet(ds, page) { dsRequest.value = { ds, page }; tab.value = 'datasheets' }
provide('nav', { dsRequest, openDatasheet, goTab: (k) => { tab.value = k } })

const activeId = computed(() => boards.activeId)
const activeDoc = computed(() => docTabs.value.find((d) => d.id === tab.value) || null)
const current = computed(() => TABS.find((t) => t.key === tab.value)?.comp || OverviewView)

async function switchBoard(id) {
  if (!id || id === boards.activeId) return
  boards.activeId = id   // optimistic: keep the <select> on the new value + trigger onActive now,
  try { await boards.setActive(id) }   // even if an SSE re-render lands during the persist round-trip
  catch (e) { console.error('persist active board failed', e) }
}
async function addBoard() {
  const repo = prompt('Path to a KiCad project repo to adopt (runs kb init):')
  if (!repo) return
  try { await boards.addBoard(repo.trim()) } catch (e) { alert('Add board failed: ' + e) }
}

async function onActive(bid) {
  if (!bid) return
  tab.value = 'overview'
  docTabs.value = []
  audit.load(bid)
  live.open(bid)
  try { docTabs.value = (await getJSON(boardUrl(bid, 'docs'))).tabs } catch { /* none */ }
}

watch(activeId, (b) => onActive(b))
watch(() => live.pcbMtime, () => { if (boards.activeId) audit.load(boards.activeId) })

function onDocClick(e) { if (!e.target.closest?.('[data-boardmenu]')) boardMenu.value = false }
onMounted(async () => {
  document.addEventListener('click', onDocClick)
  try { await boards.load() } catch (e) { console.error(e) }
  onActive(boards.activeId)
})
</script>

<template>
  <div class="h-full flex flex-col overflow-x-hidden font-mono text-[clamp(13px,0.4vw+11.5px,14px)]">
    <!-- top bar -->
    <header class="relative flex items-center gap-2 sm:gap-3 flex-wrap px-3 py-1.5 sm:px-4 sm:py-2 bg-head border-b border-line sticky top-0 z-20">
      <h1 class="font-bold text-[13px] sm:text-[15px] m-0 flex items-center gap-1.5 whitespace-nowrap" title="KiCad Cockpit">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"
             class="w-5 h-5 text-info shrink-0" aria-label="KiCad Cockpit">
          <rect x="7" y="7" width="10" height="10" rx="1.5" />
          <circle cx="9.6" cy="9.6" r="0.9" fill="currentColor" stroke="none" />
          <path d="M7 10H4M7 12H4M7 14H4M17 10h3M17 12h3M17 14h3M10 7V4M12 7V4M14 7V4M10 17v3M12 17v3M14 17v3" />
        </svg>
        <span class="hidden sm:inline">KiCad Cockpit</span>
      </h1>
      <div class="flex rounded-md overflow-hidden border border-line">
        <button class="px-3 py-1" :class="section === 'board' ? 'bg-[#1e2a38] text-white' : 'text-muted'" @click="section = 'board'">Board</button>
        <button class="px-3 py-1" :class="section === 'library' ? 'bg-[#1e2a38] text-white' : 'text-muted'" @click="section = 'library'">Library</button>
      </div>
      <template v-if="section === 'board'">
        <!-- mobile: board picker + actions live behind this menu button -->
        <button data-boardmenu class="sm:hidden btn !py-1 inline-flex items-center gap-1 min-w-0 max-w-[42vw]"
                @click.stop="boardMenu = !boardMenu">
          <span class="truncate">{{ boards.active?.title || 'board' }}</span>
          <span class="text-[10px] opacity-70">▾</span>
        </button>
        <!-- board picker + add actions: inline on ≥sm, a dropdown sheet on mobile -->
        <div data-boardmenu :class="boardMenu ? 'flex' : 'hidden'"
             class="sm:!flex flex-col items-stretch gap-2 absolute top-full left-0 right-0 z-30 p-3 bg-head border-b border-line shadow-lg
                    sm:static sm:flex-row sm:items-center sm:gap-3 sm:p-0 sm:border-0 sm:shadow-none">
          <select :value="boards.activeId || ''" @change="switchBoard($event.target.value); boardMenu = false"
                  class="bg-[#2d2f34] border border-line rounded-md px-2 py-1.5 sm:py-1 text-fg w-full sm:w-auto">
            <option v-for="b in boards.boards" :key="b.id" :value="b.id">{{ b.title }}</option>
          </select>
          <div class="flex gap-2">
            <button class="btn flex-1 sm:flex-none" @click="addBoard">+ Board</button>
            <button class="btn flex-1 sm:flex-none" @click="showNewProduct = true">+ Product</button>
          </div>
        </div>
        <!-- git sync: always visible next to the board selection so a stale checkout is obvious -->
        <GitStatus :bid="boards.activeId" @pulled="onActive(boards.activeId)" />
        <!-- audit verdict: only where it's the subject of the page (Overview / Audit) -->
        <template v-if="tab === 'overview' || tab === 'audit'">
          <span v-if="audit.running" class="px-2.5 py-1 rounded-full font-bold bg-[#2d2f34] text-muted inline-flex items-center gap-1.5 cursor-pointer" @click="tab = 'audit'">
            <span class="inline-block w-3 h-3 border-2 border-info border-t-transparent rounded-full animate-spin"></span>auditing…
          </span>
          <button v-else-if="audit.notRun" class="btn !py-0.5 !px-2.5 text-xs rounded-full" @click="audit.run(boards.activeId)"
                  title="run DRC/ERC (~19s)">Run audit</button>
          <span v-else-if="audit.verdict" class="px-2.5 py-1 rounded-full font-bold cursor-pointer"
                :class="[audit.fail ? 'bg-[#3d1717] text-err' : 'bg-[#143d28] text-ok', audit.stale ? 'opacity-60' : '']"
                :title="audit.stale ? 'board changed since this audit — click to re-run' : 'open audit'"
                @click="audit.stale ? audit.run(boards.activeId) : (tab = 'audit')">
            {{ audit.fail ? 'FAIL' : 'PASS' }} — {{ audit.verdict.err_checks }}e / {{ audit.verdict.warn_checks }}w<span v-if="audit.stale"> · stale ↻</span>
          </span>
        </template>
      </template>
      <span class="flex-1"></span>
      <!-- silent while the live stream is healthy; only surfaces when it drops (view may be stale) -->
      <span v-if="!live.connected" class="text-xs inline-flex items-center gap-1"
            :class="live.everConnected ? 'text-warn' : 'text-muted'"
            :title="live.everConnected ? 'lost the live connection — this view may be stale (reconnecting automatically)' : 'connecting to live updates…'">
        ● {{ live.everConnected ? 'reconnecting…' : 'connecting…' }}
      </span>
    </header>

    <!-- BOARD section -->
    <template v-if="section === 'board'">
      <BoardNav v-model="tab" :tabs="TABS" :doc-tabs="docTabs" />
      <main class="flex-1 min-h-0 overflow-hidden">
        <template v-if="activeId">
          <KeepAlive>
            <DocView v-if="activeDoc" :key="activeId + activeDoc.id" :bid="activeId" :kind="activeDoc.kind" :dref="activeDoc.ref" />
            <component v-else :is="current" :key="activeId + tab" :bid="activeId" />
          </KeepAlive>
        </template>
        <div v-else class="p-8 text-muted">No boards found. Use “+ Product” to scaffold a new one, or “+ Board” to adopt an existing KiCad project.</div>
      </main>
    </template>

    <!-- LIBRARY section -->
    <main v-else class="flex-1 min-h-0 overflow-hidden">
      <LibraryView />
    </main>

    <NewProductModal v-if="showNewProduct" @close="showNewProduct = false" />
  </div>
</template>
