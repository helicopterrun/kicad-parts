<script setup>
import { ref, computed, watch, onMounted } from 'vue'
import { useStage } from '../../stores/stage'

const props = defineProps({ bid: String })
const stage = useStage()

const label = ref('')
const executable = ref('')
const args = ref('')
const busy = ref(false)

const data = computed(() => stage.data)

async function add() {
  if (!label.value.trim() || !executable.value.trim()) return
  busy.value = true
  const command = [executable.value.trim(), ...args.value.split('\n').map((v) => v.trim()).filter(Boolean)]
  try {
    await stage.addJob(props.bid, label.value.trim(), command)
    label.value = ''; executable.value = ''; args.value = ''
  } catch { /* error shown from store */ }
  finally { busy.value = false }
}
async function clearQueue() {
  if (!confirm(`Clear all ${stage.jobs.length} queued job(s)?`)) return
  await stage.clear(props.bid)
}
async function runNow() {
  if (!confirm('Run every queued command now, ignoring the KiCad lock state?')) return
  await stage.run(props.bid)
}

watch(() => props.bid, (b) => stage.load(b))
onMounted(() => stage.load(props.bid))
</script>

<template>
  <div class="h-full overflow-auto px-4 py-4 max-w-[1000px] mx-auto">
    <div class="flex items-center gap-3 mb-3 text-xs">
      <span class="inline-flex items-center gap-1.5 px-2 py-0.5 rounded border"
            :class="data?.open ? 'text-warn border-[#4a3a1a]' : 'text-ok border-[#1f3a26]'">
        ● KiCad {{ data?.open ? 'open' : 'closed' }}
        <span class="text-muted">· {{ data?.locks?.length || 0 }} lock(s)</span>
      </span>
      <span class="flex-1"></span>
      <span v-if="stage.running" class="inline-flex items-center gap-1.5 text-muted">
        <span class="inline-block w-3 h-3 border-2 border-info border-t-transparent rounded-full animate-spin"></span>running queue…
      </span>
    </div>
    <div v-if="stage.error" class="text-err mb-3">stage error: {{ stage.error }}</div>

    <!-- add a job -->
    <div class="bg-panel border border-line rounded-md px-3.5 py-3 mb-4">
      <h2 class="m-0 mb-2 text-[13px] text-muted uppercase tracking-wider">Add a job</h2>
      <div class="flex flex-col gap-2">
        <label class="flex flex-col gap-1">
          <span class="text-muted text-xs">Label</span>
          <input v-model="label" placeholder="Rebuild touch sheet" class="bg-head border border-line rounded px-2 py-1" />
        </label>
        <label class="flex flex-col gap-1">
          <span class="text-muted text-xs">Executable</span>
          <input v-model="executable" placeholder="python3" class="bg-head border border-line rounded px-2 py-1 font-mono" />
        </label>
        <label class="flex flex-col gap-1">
          <span class="text-muted text-xs">Arguments <span class="opacity-70">(one per line; runs from the project root)</span></span>
          <textarea v-model="args" rows="4" placeholder="scripts/build_touch_sheet.py&#10;--check"
                    class="bg-head border border-line rounded px-2 py-1 font-mono"></textarea>
        </label>
        <div><button class="btn" :disabled="busy || !label.trim() || !executable.trim()" @click="add">Add to queue</button></div>
      </div>
    </div>

    <!-- queue -->
    <div class="bg-panel border border-line rounded-md px-3.5 py-3 mb-4">
      <div class="flex items-center mb-2">
        <h2 class="m-0 text-[13px] text-muted uppercase tracking-wider">Queue — {{ stage.jobs.length }}</h2>
        <span class="flex-1"></span>
        <button class="btn mr-2" :disabled="!stage.jobs.length" @click="clearQueue">Clear</button>
        <button class="btn" :disabled="stage.running || !stage.jobs.length" @click="runNow">Run now</button>
      </div>
      <div v-if="!stage.jobs.length" class="text-muted py-2">No staged jobs — they run automatically when KiCad closes the project.</div>
      <div v-for="job in stage.jobs" :key="job.id || job.label + job.added" class="py-1.5 border-t border-dashed border-[#2c2e33] first:border-0">
        <b>{{ job.label }}</b>
        <code class="text-muted ml-2">{{ (job.cmd || job.command || []).join(' ') }}</code>
        <span v-if="job.added" class="text-muted text-xs ml-2">{{ job.added }}</span>
      </div>
    </div>

    <!-- hooks + last run -->
    <div class="grid md:grid-cols-2 gap-4">
      <div class="bg-panel border border-line rounded-md px-3.5 py-3">
        <h2 class="m-0 mb-2 text-[13px] text-muted uppercase tracking-wider">On-close hooks</h2>
        <div v-if="!stage.hooks.length" class="text-muted py-2">No recurring hooks configured.</div>
        <div v-for="hook in stage.hooks" :key="hook.id || hook.label" class="py-1.5 border-t border-dashed border-[#2c2e33] first:border-0">
          <b>{{ hook.label }}</b>
          <code class="text-muted ml-2">{{ (hook.cmd || []).join(' ') }}</code>
        </div>
      </div>
      <div class="bg-panel border border-line rounded-md px-3.5 py-3">
        <h2 class="m-0 mb-2 text-[13px] text-muted uppercase tracking-wider">Last run</h2>
        <div v-if="!data?.last_run" class="text-muted py-2">No completed jobs yet.</div>
        <template v-else>
          <div class="text-muted text-xs mb-1">{{ data.last_run.finished }}</div>
          <div v-for="(r, i) in data.last_run.results" :key="i" class="py-1 border-t border-dashed border-[#2c2e33] first:border-0">
            <span class="inline-block min-w-[42px] text-center rounded text-[10px] px-1.5 py-px mr-1.5 font-bold uppercase"
                  :class="r.ok ? 'bg-[#16281c] text-ok' : 'bg-[#3d1717] text-err'">{{ r.ok ? 'pass' : 'fail' }}</span>
            {{ r.label }}
          </div>
        </template>
      </div>
    </div>
  </div>
</template>
