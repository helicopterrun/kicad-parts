<script setup>
import { ref, computed, watch, provide, onMounted } from 'vue'
import { useBoards } from './stores/boards'
import { useAudit } from './stores/audit'
import { useLive } from './stores/live'
import { getJSON, boardUrl } from './api'

import AuditView from './components/board/AuditView.vue'
import SchematicView from './components/board/SchematicView.vue'
import Pcb2dView from './components/board/Pcb2dView.vue'
import Pcb3dView from './components/board/Pcb3dView.vue'
import PartsView from './components/board/PartsView.vue'
import DatasheetsView from './components/board/DatasheetsView.vue'
import DocView from './components/board/DocView.vue'
import LibraryView from './components/library/LibraryView.vue'

const section = ref('board')   // 'board' | 'library'
const boards = useBoards()
const audit = useAudit()
const live = useLive()

const TABS = [
  { key: 'audit', label: 'Audit', comp: AuditView },
  { key: 'schematic', label: 'Schematic', comp: SchematicView },
  { key: 'pcb2d', label: 'PCB 2D', comp: Pcb2dView },
  { key: 'pcb3d', label: 'PCB 3D', comp: Pcb3dView },
  { key: 'parts', label: 'Parts', comp: PartsView },
  { key: 'datasheets', label: 'Datasheets', comp: DatasheetsView },
]
const tab = ref('audit')
const docTabs = ref([])

// Parts → Datasheets deep-link: PartsView calls openDatasheet, DatasheetsView watches dsRequest.
const dsRequest = ref(null)
function openDatasheet(ds, page) { dsRequest.value = { ds, page }; tab.value = 'datasheets' }
provide('nav', { dsRequest, openDatasheet, goTab: (k) => { tab.value = k } })

const activeId = computed(() => boards.activeId)
const current = computed(() => TABS.find((t) => t.key === tab.value)?.comp || AuditView)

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
  tab.value = 'audit'
  docTabs.value = []
  audit.load(bid)
  live.open(bid)
  try { docTabs.value = await getJSON(boardUrl(bid, 'tabs')) } catch { /* none */ }
}

watch(activeId, (b) => onActive(b))
watch(() => live.pcbMtime, () => { if (boards.activeId) audit.load(boards.activeId) })

onMounted(async () => {
  try { await boards.load() } catch (e) { console.error(e) }
  onActive(boards.activeId)
})
</script>

<template>
  <div class="h-full flex flex-col font-mono text-[13px]">
    <!-- top bar -->
    <header class="flex items-center gap-3 flex-wrap px-4 py-2 bg-head border-b border-line sticky top-0 z-20">
      <h1 class="font-bold text-[15px] m-0">KiCad Cockpit</h1>
      <div class="flex rounded-md overflow-hidden border border-line">
        <button class="px-3 py-1" :class="section === 'board' ? 'bg-[#1e2a38] text-white' : 'text-muted'" @click="section = 'board'">Board</button>
        <button class="px-3 py-1" :class="section === 'library' ? 'bg-[#1e2a38] text-white' : 'text-muted'" @click="section = 'library'">Library</button>
      </div>
      <template v-if="section === 'board'">
        <select :value="boards.activeId || ''" @change="switchBoard($event.target.value)"
                class="bg-[#2d2f34] border border-line rounded-md px-2 py-1 text-fg">
          <option v-for="b in boards.boards" :key="b.id" :value="b.id">{{ b.title }}</option>
        </select>
        <button class="btn" @click="addBoard">+ Board</button>
        <span v-if="audit.verdict" class="px-2.5 py-1 rounded-full font-bold"
              :class="audit.fail ? 'bg-[#3d1717] text-err' : 'bg-[#143d28] text-ok'">
          {{ audit.fail ? 'FAIL' : 'PASS' }} — {{ audit.verdict.err_checks }}e / {{ audit.verdict.warn_checks }}w
        </span>
      </template>
      <span class="flex-1"></span>
      <span class="text-xs" :class="live.connected ? 'text-ok' : 'text-muted'" title="live updates">
        ● {{ live.connected ? 'live' : '…' }}
      </span>
    </header>

    <!-- BOARD section -->
    <template v-if="section === 'board'">
      <nav class="flex gap-0.5 bg-[#101113] border-b border-line px-2 overflow-x-auto">
        <button v-for="t in TABS" :key="t.key" @click="tab = t.key"
                class="px-3.5 py-2 font-semibold whitespace-nowrap border-b-2"
                :class="tab === t.key ? 'text-fg border-info' : 'text-muted border-transparent hover:text-fg'">
          {{ t.label }}
        </button>
        <button v-for="(d, i) in docTabs" :key="'doc' + i" @click="tab = 'doc' + i"
                class="px-3.5 py-2 font-semibold whitespace-nowrap border-b-2"
                :class="tab === 'doc' + i ? 'text-fg border-info' : 'text-muted border-transparent hover:text-fg'">
          {{ d.title }}
        </button>
      </nav>
      <main class="flex-1 min-h-0 overflow-hidden">
        <template v-if="activeId">
          <KeepAlive>
            <DocView v-if="tab.startsWith('doc')" :key="activeId + tab" :bid="activeId" :index="Number(tab.slice(3))" />
            <component v-else :is="current" :key="activeId + tab" :bid="activeId" />
          </KeepAlive>
        </template>
        <div v-else class="p-8 text-muted">No boards found. Use “+ Board” to adopt a KiCad project.</div>
      </main>
    </template>

    <!-- LIBRARY section -->
    <main v-else class="flex-1 min-h-0 overflow-hidden">
      <LibraryView />
    </main>
  </div>
</template>
