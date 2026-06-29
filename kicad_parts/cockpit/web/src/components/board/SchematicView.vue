<script setup>
import { computed } from 'vue'
import { boardUrl } from '../../api'
import { useLive } from '../../stores/live'

const props = defineProps({ bid: String })
const live = useLive()
const src = computed(() => boardUrl(props.bid, 'sch.pdf') + '?t=' + live.schMtime)
</script>

<template>
  <div class="h-full flex flex-col">
    <div class="flex gap-2.5 items-center flex-wrap px-3 py-2 bg-head border-b border-line">
      <span class="text-muted">Schematic</span>
      <a class="btn btn-primary" :href="src" target="_blank" rel="noopener">Open in PDF viewer ↗</a>
      <a class="btn" :href="src" download="schematic.pdf">Download</a>
      <span class="text-muted text-xs">On iPad/iOS, tap “Open” for zoom &amp; pages.</span>
    </div>
    <iframe :src="src" class="flex-1 w-full border-0 bg-white" title="schematic"></iframe>
  </div>
</template>
