<script setup>
import { ref, computed, watch, onMounted } from 'vue'
import { useRelease } from '../../stores/release'

const props = defineProps({ bid: String })
const release = useRelease()
const copied = ref(false)

const data = computed(() => release.data)
const verdict = computed(() => {
  if (release.running) return { cls: 'text-info border-line', title: 'Checking readiness…' }
  if (data.value?.status === 'error') return { cls: 'text-err border-[#4a2a2a]', title: 'Readiness check failed' }
  if (release.checked) {
    return data.value.ready
      ? { cls: 'text-ok border-[#1f3a26]', title: 'Ready to freeze' }
      : { cls: 'text-warn border-[#4a3a1a]', title: 'Release blocked' }
  }
  return { cls: 'text-muted border-line', title: 'Readiness not checked' }
})
const command = 'kb release-freeze v0.1 --config kicad-bench.toml'
const sevCls = {
  error: 'bg-[#3d1717] text-err', warn: 'bg-[#3a3115] text-warn',
  allowed: 'bg-[#1e2a38] text-info', info: 'bg-[#1e2a38] text-info', ok: 'bg-[#16281c] text-ok',
}

async function copyCommand() {
  await navigator.clipboard.writeText(command)
  copied.value = true
  setTimeout(() => { copied.value = false }, 1500)
}

watch(() => props.bid, (b) => release.load(b))
onMounted(() => release.load(props.bid))
</script>

<template>
  <div class="h-full overflow-auto px-4 py-4 max-w-[1000px] mx-auto">
    <div class="flex items-center gap-3 mb-3 text-xs text-muted">
      <span>Verify ERC, DRC, layout, and BOM sourcing before freezing a release record.</span>
      <span class="flex-1"></span>
      <span v-if="release.running" class="inline-flex items-center gap-1.5">
        <span class="inline-block w-3 h-3 border-2 border-info border-t-transparent rounded-full animate-spin"></span>checking…
      </span>
      <button class="btn" :disabled="release.running" @click="release.check(props.bid)">
        {{ release.checked ? 'Re-check' : 'Check readiness' }}
      </button>
    </div>
    <div v-if="release.error" class="text-err mb-3">{{ release.error }}</div>
    <div v-if="data?.status === 'error'" class="text-err mb-3">{{ data.error }}</div>

    <!-- verdict banner -->
    <div class="bg-panel border rounded-md px-4 py-3 mb-4" :class="verdict.cls.split(' ')[1]">
      <div class="font-bold text-[15px]" :class="verdict.cls.split(' ')[0]">{{ verdict.title }}</div>
      <div class="text-muted text-xs mt-1">
        {{ data?.summary || 'Run the readiness gate against the latest saved design files.' }}
        <span v-if="release.checked && !data.laid_out"> · board not laid out yet</span>
      </div>
    </div>

    <!-- findings -->
    <div v-if="data?.findings?.length" class="bg-panel border border-line rounded-md px-3.5 py-3 mb-4">
      <h2 class="m-0 mb-2 text-[13px] text-muted uppercase tracking-wider">Readiness checks</h2>
      <div v-for="(f, i) in data.findings" :key="i" class="py-1 border-t border-dashed border-[#2c2e33] first:border-0">
        <span class="inline-block min-w-[42px] text-center rounded text-[10px] px-1.5 py-px mr-1.5 font-bold uppercase"
              :class="sevCls[f.severity] || sevCls.info">{{ f.severity }}</span>
        {{ f.message }}
        <span v-if="f.where" class="text-muted">[{{ f.where }}]</span>
        <div v-if="f.detail" class="text-muted text-xs pl-[49px]">{{ f.detail }}</div>
      </div>
    </div>

    <!-- explicit CLI handoff -->
    <div class="bg-panel border border-line rounded-md px-3.5 py-3">
      <h2 class="m-0 mb-2 text-[13px] text-muted uppercase tracking-wider">Freeze from the terminal</h2>
      <p class="text-muted text-xs m-0 mb-2">
        The irreversible commit + annotated tag stays in the CLI. Pick the final version,
        verify the whole product, then run:
      </p>
      <div class="flex items-center gap-2 bg-head border border-line rounded px-2 py-1.5">
        <code class="flex-1 overflow-x-auto whitespace-nowrap">{{ command }}</code>
        <button class="btn" @click="copyCommand">{{ copied ? 'copied' : 'copy' }}</button>
      </div>
      <p class="text-muted text-xs m-0 mt-2">
        Gates every configured board, exports to <code>releases/&lt;version&gt;/</code>, commits, and tags. It never pushes.
      </p>
    </div>
  </div>
</template>
