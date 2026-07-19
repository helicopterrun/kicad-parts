<script setup>
// Board diff tab (kb board-diff): what changed on the PCB between two git revisions.
// Two revision pickers, a structural summary (the part that is actually actionable),
// and an on-demand colour overlay. Read-only end to end — the backend reads history
// with `git show`, never a checkout.
import { computed, onMounted, watch } from 'vue'
import { useBoardDiff } from '../../stores/boarddiff'

const props = defineProps({ bid: String })
const diff = useBoardDiff()

onMounted(() => diff.loadRevisions(props.bid))
watch(() => props.bid, (b) => diff.loadRevisions(b))

const d = computed(() => diff.delta)

function fmtMove(m) {
  const bits = []
  if (m.dx || m.dy) bits.push(`${m.dx >= 0 ? '+' : ''}${m.dx}, ${m.dy >= 0 ? '+' : ''}${m.dy} mm`)
  if (m.drot) bits.push(`${m.drot >= 0 ? '+' : ''}${m.drot}°`)
  if (m.flipped) bits.push('flipped')
  return bits.join(' · ')
}
</script>

<template>
  <div class="p-3">
    <div class="flex flex-wrap gap-2 items-center mb-3">
      <label class="text-muted text-xs">from</label>
      <select v-model="diff.old" class="bg-panel border border-line rounded px-2 py-1 text-xs max-w-[26rem]">
        <option v-for="r in diff.revisions" :key="r.sha" :value="r.sha">
          {{ r.short }} · {{ r.when }} · {{ r.subject }}
        </option>
      </select>

      <label class="text-muted text-xs">to</label>
      <select v-model="diff.new" class="bg-panel border border-line rounded px-2 py-1 text-xs max-w-[26rem]">
        <option value="">working tree (uncommitted)</option>
        <option v-for="r in diff.revisions" :key="r.sha" :value="r.sha">
          {{ r.short }} · {{ r.when }} · {{ r.subject }}
        </option>
      </select>

      <button @click="diff.run()" :disabled="diff.loading || !diff.old"
              class="px-2.5 py-1 rounded border border-line text-xs hover:border-fg disabled:opacity-50">
        {{ diff.loading ? 'comparing…' : 'Compare' }}
      </button>
      <button v-if="diff.data && !diff.data.error" @click="diff.showOverlay = !diff.showOverlay"
              class="px-2.5 py-1 rounded border border-line text-xs hover:border-fg">
        {{ diff.showOverlay ? 'Hide overlay' : 'Show overlay' }}
      </button>
    </div>

    <div v-if="diff.error" class="text-err text-xs mb-2">{{ diff.error }}</div>
    <div v-if="!diff.revisions.length" class="text-muted text-center py-12">
      No commits touching this board file — is it inside a git repository?
    </div>

    <template v-if="d">
      <div class="text-xs text-muted mb-2">
        <b class="text-fg">{{ diff.data.summary }}</b>
        &nbsp;·&nbsp; copper {{ d.track_delta >= 0 ? '+' : '' }}{{ d.track_delta }} track(s),
        {{ d.via_delta >= 0 ? '+' : '' }}{{ d.via_delta }} via(s)
      </div>

      <div v-if="!diff.changeCount && !d.track_delta && !d.via_delta"
           class="text-muted text-center py-8">
        Nothing structural changed between these revisions.
      </div>

      <div class="grid gap-3" style="grid-template-columns: repeat(auto-fit, minmax(18rem, 1fr))">
        <div v-if="d.added_refs.length" class="bg-panel border border-line rounded-md p-2.5">
          <div class="text-xs font-semibold mb-1 text-ok">{{ d.added_refs.length }} component(s) added</div>
          <div class="text-xs text-muted break-words">{{ d.added_refs.join(', ') }}</div>
        </div>
        <div v-if="d.removed_refs.length" class="bg-panel border border-line rounded-md p-2.5">
          <div class="text-xs font-semibold mb-1 text-err">{{ d.removed_refs.length }} component(s) removed</div>
          <div class="text-xs text-muted break-words">{{ d.removed_refs.join(', ') }}</div>
        </div>
        <div v-if="d.changed_footprints.length" class="bg-panel border border-line rounded-md p-2.5">
          <div class="text-xs font-semibold mb-1 text-warn">{{ d.changed_footprints.length }} footprint change(s)</div>
          <div v-for="c in d.changed_footprints" :key="c.ref" class="text-xs text-muted">
            <b class="text-fg">{{ c.ref }}</b> {{ c.from }} → {{ c.to }}
          </div>
        </div>
        <div v-if="d.moved.length" class="bg-panel border border-line rounded-md p-2.5">
          <div class="text-xs font-semibold mb-1">{{ d.moved.length }} component(s) moved</div>
          <div v-for="m in d.moved" :key="m.ref" class="text-xs text-muted">
            <b class="text-fg">{{ m.ref }}</b> {{ fmtMove(m) }}
          </div>
        </div>
        <div v-if="d.added_nets.length || d.removed_nets.length || d.changed_nets.length"
             class="bg-panel border border-line rounded-md p-2.5">
          <div class="text-xs font-semibold mb-1">net changes</div>
          <div v-if="d.added_nets.length" class="text-xs text-muted">
            <span class="text-ok">+</span> {{ d.added_nets.join(', ') }}
          </div>
          <div v-if="d.removed_nets.length" class="text-xs text-muted">
            <span class="text-err">−</span> {{ d.removed_nets.join(', ') }}
          </div>
          <div v-if="d.changed_nets.length" class="text-xs text-muted">
            <span class="text-warn">~</span> {{ d.changed_nets.join(', ') }}
          </div>
        </div>
      </div>

      <div v-if="diff.showOverlay" class="mt-3">
        <div class="text-xs text-muted mb-1">
          <span class="text-err">red</span> = only in the older revision ·
          <span class="text-info">blue</span> = only in the newer · white = unchanged
        </div>
        <img :src="diff.overlayUrl" alt="board overlay"
             class="w-full rounded border border-line bg-[#101014]" />
      </div>
    </template>
  </div>
</template>
