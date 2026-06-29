<script setup>
import { ref, onMounted } from 'vue'
import { useLib } from '../../stores/lib'

const lib = useLib()
const items = ref([])
const busy = ref(false)

async function reload() { items.value = await lib.standard() }
async function add(it) {
  busy.value = true
  try { await lib.addStandard(it.id); await reload() } finally { busy.value = false }
}
onMounted(reload)
</script>

<template>
  <div class="h-full overflow-auto p-3">
    <div class="text-muted text-xs mb-2">Shipped standard parts — one click seeds the Wishlist.</div>
    <table class="w-full text-sm">
      <thead>
        <tr class="text-muted text-left border-b border-line">
          <th class="p-1.5">Part</th><th>Function</th><th>In catalog</th><th></th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="it in items" :key="it.id" class="border-t border-line">
          <td class="p-1.5 font-semibold">{{ it.id }}</td>
          <td class="text-muted">{{ it.function || it.description || '' }}</td>
          <td><span :class="it.in_catalog ? 'text-ok' : 'text-muted'">{{ it.in_catalog ? (it.stage || 'yes') : '—' }}</span></td>
          <td><button class="chip" :disabled="it.in_catalog || busy" @click="add(it)">+ wishlist</button></td>
        </tr>
      </tbody>
    </table>
  </div>
</template>
