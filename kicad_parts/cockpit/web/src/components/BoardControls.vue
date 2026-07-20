<script setup>
// The board working-set controls — section toggle, board picker, add actions, git sync,
// and audit verdict. Rendered inline in the desktop header (layout="row") and stacked at
// the top of the mobile nav drawer (layout="stack"), so this markup lives in one place.
import { computed } from 'vue'
import { useBoards } from '../stores/boards'
import { useAudit } from '../stores/audit'
import GitStatus from './board/GitStatus.vue'

const section = defineModel('section')       // 'board' | 'library'
const tab = defineModel('tab')
defineEmits(['new-board', 'new-product', 'add-github', 'pulled'])
const props = defineProps({ layout: { type: String, default: 'row' } })

const boards = useBoards()
const audit = useAudit()

async function switchBoard(id) {
  if (!id || id === boards.activeId) return
  boards.activeId = id                        // optimistic; App watches activeId → onActive
  try { await boards.setActive(id) } catch (e) { console.error('persist active board failed', e) }
}
async function switchProduct(key) {
  if (!key || key === boards.activeProductKey) return
  const target = boards.boards.find((b) => (b.product_key || b.config_path || b.id) === key)
  if (!target) return
  boards.activeId = target.id
  try { await boards.setActive(target.id) } catch (e) { console.error('persist active product failed', e) }
}
// Audit verdict is a status readout: always shown in the drawer; in the compact header only
// where it's the subject of the page (Overview / Audit), to save space.
const showAudit = computed(() =>
  props.layout === 'stack' || tab.value === 'overview' || tab.value === 'audit')
</script>

<template>
  <div :class="layout === 'stack'
        ? 'flex flex-col items-stretch gap-2.5'
        : 'flex flex-row items-center gap-3 flex-wrap'">
    <!-- board vs library -->
    <div class="flex rounded-md overflow-hidden border border-line" :class="layout === 'stack' ? 'self-start' : ''">
      <button class="px-3 py-1" :class="section === 'board' ? 'bg-[#1e2a38] text-white' : 'text-muted'" @click="section = 'board'">Board</button>
      <button class="px-3 py-1" :class="section === 'library' ? 'bg-[#1e2a38] text-white' : 'text-muted'" @click="section = 'library'">Library</button>
    </div>

    <template v-if="section === 'board'">
      <select :value="boards.activeProductKey || ''" @change="switchProduct($event.target.value)"
              class="bg-[#2d2f34] border border-line rounded-md px-2 py-1.5 sm:py-1 text-fg w-full sm:w-auto">
        <option v-for="p in boards.products" :key="p.key" :value="p.key">{{ p.name }}</option>
      </select>
      <select :value="boards.activeId || ''" @change="switchBoard($event.target.value)"
              class="bg-[#2d2f34] border border-line rounded-md px-2 py-1.5 sm:py-1 text-fg w-full sm:w-auto">
        <option v-for="b in boards.boardsForActiveProduct" :key="b.id" :value="b.id">{{ b.board || b.title }}</option>
      </select>
      <div class="flex gap-2 flex-wrap">
        <button class="btn flex-1 sm:flex-none" @click="$emit('new-board')">New Board</button>
        <button class="btn flex-1 sm:flex-none" @click="$emit('new-product')">New Product</button>
        <button class="btn flex-1 sm:flex-none" @click="$emit('add-github')">Add from GitHub</button>
      </div>

      <GitStatus :bid="boards.activeId" @pulled="$emit('pulled')" />

      <template v-if="showAudit">
        <span v-if="audit.running" class="px-2.5 py-1 rounded-full font-bold bg-[#2d2f34] text-muted inline-flex items-center gap-1.5 cursor-pointer self-start" @click="tab = 'audit'">
          <span class="inline-block w-3 h-3 border-2 border-info border-t-transparent rounded-full animate-spin"></span>auditing…
        </span>
        <button v-else-if="audit.notRun" class="btn !py-0.5 !px-2.5 text-xs rounded-full self-start" @click="audit.run(boards.activeId)"
                title="run DRC/ERC (~19s)">Run audit</button>
        <span v-else-if="audit.verdict" class="px-2.5 py-1 rounded-full font-bold cursor-pointer self-start"
              :class="[audit.fail ? 'bg-[#3d1717] text-err' : 'bg-[#143d28] text-ok', audit.stale ? 'opacity-60' : '']"
              :title="audit.stale ? 'board changed since this audit — click to re-run' : 'open audit'"
              @click="audit.stale ? audit.run(boards.activeId) : (tab = 'audit')">
          {{ audit.fail ? 'FAIL' : 'PASS' }} — {{ audit.verdict.err_checks }}e / {{ audit.verdict.warn_checks }}w<span v-if="audit.stale"> · stale ↻</span>
        </span>
      </template>
    </template>
  </div>
</template>
