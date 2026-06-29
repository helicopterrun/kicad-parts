<script setup>
import { computed } from 'vue'
import { boardUrl } from '../../api'

// Handles both kinds of design-doc tab: toml-configured HTML guides (served raw) and
// auto-discovered markdown design docs (rendered to a dark HTML page server-side).
const props = defineProps({ bid: String, kind: String, dref: [String, Number] })
const src = computed(() =>
  props.kind === 'md'
    ? boardUrl(props.bid, 'doc-md?name=' + encodeURIComponent(props.dref))
    : boardUrl(props.bid, 'doc/' + props.dref))
</script>

<template>
  <iframe :src="src" class="h-full w-full border-0"
          :class="kind === 'md' ? 'bg-[#0d0f12]' : 'bg-white'" title="doc"></iframe>
</template>
