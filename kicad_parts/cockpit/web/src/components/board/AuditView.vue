<script setup>
import { ref, computed } from 'vue'
import { useAudit } from '../../stores/audit'

const props = defineProps({ bid: String })
const audit = useAudit()
const issuesOnly = ref(false)
const open = ref({})

const data = computed(() => audit.data)
const fixNext = computed(() => {
  const out = []
  for (const s of data.value?.sections || [])
    for (const c of s.checks)
      for (const f of c.findings) if (f.severity === 'error') out.push({ check: c.title, f })
  return out
})
function shownChecks(s) {
  return s.checks.filter((c) => !issuesOnly.value || c.glyph !== 'ok')
}
function shownFindings(c) {
  return c.findings.filter((f) => !issuesOnly.value || f.severity !== 'info')
}
// default-open error checks; a manual toggle overrides that default
function isOpen(s, c) { return open.value[s + '|' + c.title] ?? (c.glyph === 'error') }
function toggle(s, c) { open.value[s + '|' + c.title] = !isOpen(s, c) }
const glyphColor = { error: 'border-l-err', warn: 'border-l-warn', ok: 'border-l-ok' }
</script>

<template>
  <div class="h-full overflow-auto px-4 py-4 max-w-[1000px] mx-auto">
    <div class="flex items-center gap-3 mb-3 text-muted text-xs">
      <label class="cursor-pointer"><input type="checkbox" v-model="issuesOnly" /> issues only</label>
      <span v-if="audit.stale" class="text-warn">board changed since this audit — stale</span>
      <span class="flex-1"></span>
      <span v-if="audit.running" class="inline-flex items-center gap-1.5 text-muted">
        <span class="inline-block w-3 h-3 border-2 border-info border-t-transparent rounded-full animate-spin"></span>auditing… (~19s)
      </span>
      <button class="btn" :disabled="audit.running" @click="audit.run(props.bid)">
        {{ !audit.notRun ? 'Re-run' : 'Run audit' }}
      </button>
    </div>

    <div v-if="audit.error" class="text-err">audit error: {{ audit.error }}</div>
    <div v-else-if="audit.notRun && !audit.running" class="text-muted text-center py-12">
      Audit not run yet — click <b class="text-fg">Run audit</b> to run DRC/ERC (~19s).
    </div>

    <div v-if="fixNext.length" class="bg-[#241a1a] border border-[#4a2a2a] rounded-lg px-3.5 py-2.5 mb-4">
      <h2 class="m-0 mb-1.5 text-[13px] text-err">Fix next — {{ fixNext.length }} error(s)</h2>
      <div v-for="(x, i) in fixNext.slice(0, 40)" :key="i" class="py-0.5 border-t border-[#3a2626] first:border-0">
        {{ x.f.message }}
        <span v-if="x.f.where" class="text-muted">[{{ x.f.where }}]</span>
        <span class="text-muted"> · {{ x.check }}</span>
      </div>
    </div>

    <template v-for="s in data?.sections || []" :key="s.section">
      <div v-if="shownChecks(s).length" class="mt-4 mb-1.5 text-muted text-xs uppercase tracking-wider">
        {{ s.section }}
      </div>
      <div v-for="c in shownChecks(s)" :key="s.section + c.title"
           class="bg-panel border border-line border-l-[3px] rounded-md my-1.5 overflow-hidden"
           :class="glyphColor[c.glyph]">
        <div class="flex gap-2.5 items-baseline px-3 py-2 cursor-pointer" @click="toggle(s.section, c)">
          <span class="w-2 h-2 rounded-full self-center"
                :class="{ 'bg-err': c.glyph==='error', 'bg-warn': c.glyph==='warn', 'bg-ok': c.glyph==='ok' }"></span>
          <span class="font-semibold">{{ c.title }}</span>
          <span class="text-muted text-xs ml-auto text-right">{{ c.summary }}</span>
        </div>
        <div v-show="isOpen(s.section, c)" class="px-3 pb-2 pl-[30px]">
          <div v-for="(f, i) in shownFindings(c)" :key="i" class="py-0.5 border-t border-dashed border-[#2c2e33]">
            <span class="inline-block min-w-[42px] text-center rounded text-[10px] px-1.5 py-px mr-1.5 font-bold uppercase"
                  :class="{ 'bg-[#3d1717] text-err': f.severity==='error', 'bg-[#3a3115] text-warn': f.severity==='warn', 'bg-[#1e2a38] text-info': f.severity==='info' }">
              {{ f.severity }}
            </span>{{ f.message }}
            <span v-if="f.where" class="text-muted">[{{ f.where }}]</span>
            <div v-if="f.detail" class="text-muted text-xs pl-[49px]">{{ f.detail }}</div>
          </div>
          <div v-if="!shownFindings(c).length" class="py-0.5 text-muted">no findings</div>
        </div>
      </div>
    </template>
  </div>
</template>
