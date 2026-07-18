<script setup>
// Datasheet review tab (kb review): per-IC finding cards with severity pills,
// expandable "why" reasoning, and page-cite chips that deep-link into the
// Datasheets tab (slug -> ds index via the store's slugToDs map).
import { ref, computed, inject, onMounted, watch } from 'vue'
import { useReview } from '../../stores/review'

const props = defineProps({ bid: String })
const review = useReview()
const nav = inject('nav')
const issuesOnly = ref(false)
const open = ref({})

onMounted(() => review.load(props.bid))
watch(() => props.bid, (b) => review.load(b))

const data = computed(() => review.data)
const ics = computed(() => data.value?.ics || [])

const SEV_ORDER = { error: 0, warning: 1, info: 2 }
function shownFindings(ic) {
  const fs = ic.findings.filter((f) => !issuesOnly.value || f.severity !== 'info')
  return [...fs].sort((a, b) => SEV_ORDER[a.severity] - SEV_ORDER[b.severity])
}
function glyph(ic) {
  if (ic.status !== 'ok') return 'warn'
  if (ic.findings.some((f) => f.severity === 'error')) return 'error'
  if (ic.findings.some((f) => f.severity === 'warning')) return 'warn'
  return 'ok'
}
function isOpen(ic) { return open.value[ic.ref] ?? (glyph(ic) === 'error') }
function toggle(ic) { open.value[ic.ref] = !isOpen(ic) }
function cite(p) {
  const ds = review.slugToDs[p.slug]
  if (ds !== undefined && nav) nav.openDatasheet(ds, p.page)
}
const glyphColor = { error: 'border-l-err', warn: 'border-l-warn', ok: 'border-l-ok' }
</script>

<template>
  <div class="h-full overflow-auto px-4 py-4 max-w-[1000px] mx-auto">
    <div class="flex items-center gap-3 mb-3 text-muted text-xs">
      <label class="cursor-pointer"><input type="checkbox" v-model="issuesOnly" /> issues only</label>
      <span v-if="review.stale" class="text-warn">schematic changed since this review — stale</span>
      <span v-if="data?.model" class="text-muted">model: {{ data.model }}</span>
      <span class="flex-1"></span>
      <span v-if="review.running" class="inline-flex items-center gap-1.5 text-muted">
        <span class="inline-block w-3 h-3 border-2 border-info border-t-transparent rounded-full animate-spin"></span>reviewing… (minutes)
      </span>
      <button class="btn" :disabled="review.running" @click="review.run(props.bid)">
        {{ !review.notRun ? 'Re-run' : 'Run review' }}
      </button>
    </div>

    <div v-if="review.error" class="text-err">review error: {{ review.error }}</div>
    <div v-else-if="data?.status === 'error'" class="text-err">review failed: {{ data.error }}</div>
    <div v-else-if="review.notRun && !review.running" class="text-muted text-center py-12">
      No datasheet review yet — click <b class="text-fg">Run review</b> to have Claude read
      each IC's datasheet against the schematic (needs an API key on the server; takes minutes).
    </div>

    <template v-for="ic in ics" :key="ic.ref">
      <div class="bg-panel border border-line border-l-[3px] rounded-md my-1.5 overflow-hidden"
           :class="glyphColor[glyph(ic)]">
        <div class="flex gap-2.5 items-baseline px-3 py-2 cursor-pointer" @click="toggle(ic)">
          <span class="w-2 h-2 rounded-full self-center"
                :class="{ 'bg-err': glyph(ic)==='error', 'bg-warn': glyph(ic)==='warn', 'bg-ok': glyph(ic)==='ok' }"></span>
          <span class="font-semibold">{{ ic.ref }}</span>
          <span class="text-muted text-xs">{{ ic.mpn }}</span>
          <span class="text-muted text-xs ml-auto text-right">
            <template v-if="ic.status === 'failed'">review failed</template>
            <template v-else-if="ic.status === 'no_submission'">no findings submitted</template>
            <template v-else>{{ ic.findings.length }} finding(s)</template>
          </span>
        </div>
        <div v-show="isOpen(ic)" class="px-3 pb-2 pl-[30px]">
          <div v-if="ic.status === 'failed'" class="py-0.5 text-muted">{{ ic.error }}</div>
          <div v-for="(f, i) in shownFindings(ic)" :key="i" class="py-1 border-t border-dashed border-[#2c2e33]">
            <span class="inline-block min-w-[42px] text-center rounded text-[10px] px-1.5 py-px mr-1.5 font-bold uppercase"
                  :class="{ 'bg-[#3d1717] text-err': f.severity==='error', 'bg-[#3a3115] text-warn': f.severity==='warning', 'bg-[#1e2a38] text-info': f.severity==='info' }">
              {{ f.severity }}
            </span>{{ f.message }}
            <div class="text-muted text-xs pl-[49px] whitespace-pre-wrap">{{ f.why }}</div>
            <div v-if="f.recommendation" class="text-xs pl-[49px] text-info">→ {{ f.recommendation }}</div>
            <div v-if="f.pages.length" class="pl-[49px] pt-0.5">
              <button v-for="(p, j) in f.pages" :key="j" @click="cite(p)"
                      class="text-[10px] mr-1.5 px-1.5 py-px rounded border border-line text-muted hover:text-fg hover:border-fg"
                      :class="{ 'cursor-pointer': review.slugToDs[p.slug] !== undefined }"
                      :title="review.slugToDs[p.slug] !== undefined ? 'open in Datasheets' : 'datasheet not in this board\'s list'">
                {{ p.slug }} p{{ p.page }}
              </button>
            </div>
          </div>
          <div v-if="ic.status === 'ok' && !shownFindings(ic).length" class="py-0.5 text-muted">no findings</div>
        </div>
      </div>
    </template>
  </div>
</template>
