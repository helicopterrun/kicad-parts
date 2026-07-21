<script setup>
import { ref, computed, watch, provide, onMounted } from 'vue'
import { useBoards } from './stores/boards'
import { useAudit } from './stores/audit'
import { useAuth } from './stores/auth'
import { useLive } from './stores/live'
import { getJSON, boardUrl } from './api'

import OverviewView from './components/board/OverviewView.vue'
import AuditView from './components/board/AuditView.vue'
import ReviewView from './components/board/ReviewView.vue'
import DiffView from './components/board/DiffView.vue'
import SchematicView from './components/board/SchematicView.vue'
import Pcb2dView from './components/board/Pcb2dView.vue'
import Pcb3dView from './components/board/Pcb3dView.vue'
import PartsView from './components/board/PartsView.vue'
import BomView from './components/board/BomView.vue'
import JlcBasicView from './components/board/JlcBasicView.vue'
import DatasheetsView from './components/board/DatasheetsView.vue'
import StageView from './components/board/StageView.vue'
import ReleaseView from './components/board/ReleaseView.vue'
import NotesView from './components/board/NotesView.vue'
import DocView from './components/board/DocView.vue'
import LibraryView from './components/library/LibraryView.vue'
import BoardNav from './components/board/BoardNav.vue'
import BoardControls from './components/BoardControls.vue'
import AddGithubProductModal from './components/AddGithubProductModal.vue'
import NewBoardModal from './components/NewBoardModal.vue'
import NewProductModal from './components/NewProductModal.vue'
import ReportIssueModal from './components/ReportIssueModal.vue'
import TokenPrompt from './components/TokenPrompt.vue'

const section = ref('board')   // 'board' | 'library'
const showNewBoard = ref(false)
const showNewProduct = ref(false)
const showAddGithub = ref(false)
const showReport = ref(false)
const drawerOpen = ref(false)  // mobile nav drawer (holds board picker + git + audit + nav)
const boards = useBoards()
const audit = useAudit()
const live = useLive()
const auth = useAuth()

const TABS = [
  { key: 'overview', label: 'Overview', comp: OverviewView },
  { key: 'audit', label: 'Audit', comp: AuditView },
  { key: 'review', label: 'Review', comp: ReviewView },
  { key: 'diff', label: 'Diff', comp: DiffView },
  { key: 'schematic', label: 'Schematic', comp: SchematicView },
  { key: 'pcb2d', label: 'PCB 2D', comp: Pcb2dView },
  { key: 'pcb3d', label: 'PCB 3D', comp: Pcb3dView },
  { key: 'parts', label: 'Parts', comp: PartsView },
  { key: 'bom', label: 'BOM', comp: BomView },
  { key: 'jlcbasic', label: 'JLC Basic', comp: JlcBasicView },
  { key: 'datasheets', label: 'Datasheets', comp: DatasheetsView },
  { key: 'stage', label: 'Stage', comp: StageView },
  { key: 'notes', label: 'Notes', comp: NotesView },
  { key: 'release', label: 'Release', comp: ReleaseView },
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
watch(tab, () => { drawerOpen.value = false })   // navigating (incl. the audit chip) closes the drawer

onMounted(async () => {
  auth.listen()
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
        <span class="hidden md:inline">KiCad Cockpit</span>
      </h1>

      <!-- DESKTOP (md+): the full working-set inline -->
      <BoardControls class="hidden md:flex" layout="row" v-model:section="section" v-model:tab="tab"
                     @new-board="showNewBoard = true" @new-product="showNewProduct = true"
                     @add-github="showAddGithub = true" @pulled="onActive(boards.activeId)" />

      <!-- MOBILE (<md): a board opens the drawer to pick/inspect it; library keeps the toggle to return -->
      <button v-if="section === 'board'" class="md:hidden flex-1 min-w-0 inline-flex items-center gap-1 text-left" @click="drawerOpen = true">
        <span class="font-semibold text-fg truncate">
          {{ boards.active ? `${boards.active.product || boards.active.title} · ${boards.active.board || boards.active.title}` : 'board' }}
        </span>
        <span class="text-[10px] opacity-70 shrink-0">▾</span>
      </button>
      <BoardControls v-else class="md:hidden flex-1" layout="row" v-model:section="section" v-model:tab="tab" />

      <span class="hidden md:block flex-1"></span>
      <!-- silent while the live stream is healthy; only surfaces when it drops (view may be stale) -->
      <span v-if="!live.connected" class="text-xs inline-flex items-center gap-1"
            :class="live.everConnected ? 'text-warn' : 'text-muted'"
            :title="live.everConnected ? 'lost the live connection — this view may be stale (reconnecting automatically)' : 'connecting to live updates…'">
        ● {{ live.everConnected ? 'reconnecting…' : 'connecting…' }}
      </span>
      <!-- MOBILE hamburger: board section only (library has no sub-nav) -->
      <button v-if="section === 'board'" class="md:hidden text-fg text-2xl leading-none px-1.5 -mr-1" @click="drawerOpen = true" aria-label="Open menu">☰</button>
      <button class="btn !py-1 !px-2.5 text-xs" title="Report a bug or request a feature" @click="showReport = true">
        Report
      </button>
      <button class="btn !py-1 !px-2.5 text-xs" title="Enter or request the mutation token" @click="auth.open">
        Token
      </button>
    </header>

    <!-- BOARD section -->
    <template v-if="section === 'board'">
      <BoardNav v-model="tab" v-model:drawerOpen="drawerOpen" :tabs="TABS" :doc-tabs="docTabs">
        <template #drawer-top>
          <BoardControls layout="stack" v-model:section="section" v-model:tab="tab"
                         @new-board="showNewBoard = true; drawerOpen = false"
                         @new-product="showNewProduct = true; drawerOpen = false"
                         @add-github="showAddGithub = true; drawerOpen = false"
                         @pulled="onActive(boards.activeId)" />
        </template>
      </BoardNav>
      <main class="flex-1 min-h-0 overflow-hidden">
        <template v-if="activeId">
          <KeepAlive>
            <DocView v-if="activeDoc" :key="activeId + activeDoc.id" :bid="activeId" :kind="activeDoc.kind" :dref="activeDoc.ref" />
            <component v-else :is="current" :key="activeId + tab" :bid="activeId" />
          </KeepAlive>
        </template>
        <div v-else class="p-8 text-muted">No boards found. Use New Product or Add from GitHub to start.</div>
      </main>
    </template>

    <!-- LIBRARY section -->
    <main v-else class="flex-1 min-h-0 overflow-hidden">
      <LibraryView />
    </main>

    <NewBoardModal v-if="showNewBoard" @close="showNewBoard = false" />
    <NewProductModal v-if="showNewProduct" @close="showNewProduct = false" />
    <AddGithubProductModal v-if="showAddGithub" @close="showAddGithub = false" />
    <ReportIssueModal v-if="showReport" :board="boards.active" :section="section" :tab="tab" @close="showReport = false" />
    <TokenPrompt :board="boards.active" :section="section" :tab="tab" />
  </div>
</template>
