<script setup>
import { reactive, ref, computed } from 'vue'
import { boardUrl } from '../../api'
import { useLive } from '../../stores/live'

const props = defineProps({ bid: String })
const live = useLive()

// KiCad "Paimon-Dark" pcbnew layer colors (matches the 2D view under that theme).
const LAYERS = [
  { id: 'B.Cu', name: 'B.Cu', color: 'FF8B44' },
  { id: 'In2.Cu', name: 'In2.Cu', color: 'A9DD00' },
  { id: 'In1.Cu', name: 'In1.Cu', color: '18D4FF' },
  { id: 'F.Cu', name: 'F.Cu', color: '1B90B3' },
  { id: 'B.Mask', name: 'B.Mask', color: '005D7C' },
  { id: 'F.Mask', name: 'F.Mask', color: 'AE4E00' },
  { id: 'B.Silkscreen', name: 'B.Silk', color: 'C0D4D4' },
  { id: 'F.Silkscreen', name: 'F.Silk', color: 'CFE0E5' },
  { id: 'B.Fab', name: 'B.Fab', color: '987D7E' },
  { id: 'F.Fab', name: 'F.Fab', color: '798596' },
  { id: 'Edge.Cuts', name: 'Edge', color: 'D0D2CD' },
]
const DEFAULT_ON = ['F.Cu', 'F.Silkscreen', 'Edge.Cuts']
const on = reactive(Object.fromEntries(LAYERS.map((L) => [L.id, DEFAULT_ON.includes(L.id)])))
const mirror = ref(false)
const menuOpen = ref(false)

const t = computed(() => live.pcbMtime)
function src(L) {
  return boardUrl(props.bid, `pcb-layer.svg?layer=${encodeURIComponent(L.id)}&color=${L.color}&t=${t.value}`)
}
function preset(p) {
  const want = p === 'bottom' ? ['B.Cu', 'B.Silkscreen', 'Edge.Cuts'] : ['F.Cu', 'F.Silkscreen', 'Edge.Cuts']
  LAYERS.forEach((L) => { on[L.id] = want.includes(L.id) })
  mirror.value = p === 'bottom'
}
const allOn = computed(() => LAYERS.every((L) => on[L.id]))
function toggleAll() { const v = !allOn.value; LAYERS.forEach((L) => { on[L.id] = v }) }
</script>

<template>
  <div class="h-full flex flex-col bg-board3d">
    <div class="flex gap-2 items-center flex-wrap px-3 py-2 bg-head border-b border-line relative z-30">
      <span class="text-muted">PCB 2D</span>
      <button class="btn" :class="{ 'btn-primary': !mirror }" @click="preset('top')">Top</button>
      <button class="btn" :class="{ 'btn-primary': mirror }" @click="preset('bottom')">Bottom</button>
      <div class="relative">
        <button class="btn" @click="menuOpen = !menuOpen">Layers ▾</button>
        <div v-if="menuOpen"
             class="absolute top-full left-0 mt-1.5 z-40 bg-panel border border-line rounded-lg p-1.5 min-w-[230px] max-h-[70vh] overflow-auto shadow-2xl">
          <button class="w-full text-center font-semibold text-info py-2 border-b border-line mb-1" @click="toggleAll">
            {{ allOn ? 'All off' : 'All on' }}
          </button>
          <button v-for="L in LAYERS" :key="L.id" @click="on[L.id] = !on[L.id]"
                  class="flex items-center gap-2.5 w-full text-left p-2 rounded-md hover:bg-[#2d2f34]"
                  :class="on[L.id] ? 'bg-[#1e2a38]' : ''">
            <span class="w-4 h-4 rounded-sm border border-black/40" :style="{ background: '#' + L.color }"></span>
            <span class="flex-1">{{ L.name }}</span>
            <span class="w-4 text-center text-info" :class="on[L.id] ? 'opacity-100' : 'opacity-0'">✓</span>
          </button>
        </div>
      </div>
    </div>
    <div class="flex-1 min-h-0 flex items-center justify-center p-2.5">
      <div class="relative w-full h-full" :class="{ '-scale-x-100': mirror }">
        <img v-for="(L, i) in LAYERS" v-show="on[L.id]" :key="L.id" :src="src(L)" :alt="L.id"
             :style="{ zIndex: i }" class="absolute inset-0 w-full h-full object-contain" />
      </div>
    </div>
  </div>
</template>
