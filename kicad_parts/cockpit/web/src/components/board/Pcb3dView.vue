<script setup>
import { ref, watch, computed, onMounted, onActivated, onDeactivated } from 'vue'
import { getJSON, boardUrl } from '../../api'
import { useLive } from '../../stores/live'

const props = defineProps({ bid: String })
const live = useLive()
const side = ref('top')
const status = ref('starting')
const mtime = ref(0)
const msg = ref('starting 3D render…')
let timer = null

const imgSrc = computed(() => boardUrl(props.bid, `pcb.png?side=${side.value}&t=${mtime.value}`))
const ready = computed(() => status.value === 'ready')

async function tick() {
  if (document.hidden) return
  try {
    const s = await getJSON(boardUrl(props.bid, 'pcb3d?side=' + side.value))
    status.value = s.status
    if (s.status === 'ready') { mtime.value = s.mtime; msg.value = `3D · ${side.value} · live (re-renders on save)` }
    else if (s.status === 'rendering') msg.value = `rendering 3D ${side.value}… (~30s — first load & after each save)`
    else if (s.status === 'error') msg.value = '3D render failed: ' + (s.error || 'unknown')
    else msg.value = 'no board configured for 3D preview'
  } catch { msg.value = '3D preview unavailable' }
}
function setSide(s) { side.value = s; mtime.value = 0; status.value = 'starting'; tick() }
watch(() => live.pcbMtime, tick)
onMounted(tick)
onActivated(() => { tick(); timer = setInterval(tick, 2000) })
onDeactivated(() => clearInterval(timer))
</script>

<template>
  <div class="h-full flex flex-col bg-board3d">
    <div class="flex gap-2 items-center px-3 py-2 bg-head border-b border-line">
      <span class="text-muted">PCB 3D</span>
      <button class="btn" :class="{ 'btn-primary': side==='top' }" @click="setSide('top')">Top</button>
      <button class="btn" :class="{ 'btn-primary': side==='bottom' }" @click="setSide('bottom')">Bottom</button>
    </div>
    <div class="flex-1 min-h-0 flex flex-col items-center justify-center gap-3.5 p-3">
      <img v-show="ready" :src="imgSrc" alt="PCB 3D render" class="max-w-full max-h-full object-contain rounded-md" />
      <div class="px-3.5 py-2 border border-line rounded-md bg-panel"
           :class="{ 'text-err border-[#4a2a2a]': status==='error', 'opacity-60': ready }">
        {{ msg }}
      </div>
    </div>
  </div>
</template>
