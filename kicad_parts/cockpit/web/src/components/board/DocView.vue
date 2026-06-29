<script setup>
import { computed } from 'vue'
import { boardUrl } from '../../api'

const props = defineProps({ bid: String, index: Number })
const src = computed(() => boardUrl(props.bid, 'doc/' + props.index))
</script>

<template>
  <iframe :src="src" class="h-full w-full border-0 bg-white" title="doc"></iframe>
</template>
