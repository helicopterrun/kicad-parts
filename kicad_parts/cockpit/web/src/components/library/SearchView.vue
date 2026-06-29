<script setup>
import { ref } from 'vue'
import { useLib } from '../../stores/lib'
import { libUrl } from '../../api'

const lib = useLib()
const q = ref('')
const results = ref([])
const sel = ref(null)
const busy = ref(false)

async function run() {
  busy.value = true
  try { results.value = await lib.search(q.value) } finally { busy.value = false }
}
const symUrl = (id) => libUrl('preview/sym.svg?lib_id=' + encodeURIComponent(id))
async function addWish(r) {
  await lib.addWishlist({ description: r.description || '', mpn: '', lib_id: r.lib_id, fp_id: '' })
  alert('added ' + r.lib_id + ' to wishlist')
}
</script>

<template>
  <div class="h-full flex">
    <div class="w-1/2 flex flex-col border-r border-line">
      <div class="p-2 flex gap-2">
        <input v-model="q" @keydown.enter="run" placeholder="describe the part — 'ldo 3.3v sot-223', 'usb-c'"
               class="flex-1 bg-[#2d2f34] border border-line rounded-md px-2.5 py-1.5" />
        <button class="btn" @click="run">Search</button>
      </div>
      <div class="flex-1 overflow-auto px-2 pb-2">
        <div v-for="r in results" :key="r.lib_id" @click="sel = r"
             class="p-2 rounded-md cursor-pointer hover:bg-panel" :class="sel?.lib_id === r.lib_id ? 'bg-panel' : ''">
          <div class="flex items-baseline gap-2">
            <span class="font-semibold">{{ r.name }}</span>
            <span class="text-muted text-xs">{{ r.lib }}</span>
            <span class="flex-1"></span>
            <span v-if="r.approved" class="text-ok text-xs">approved</span>
          </div>
          <div class="text-muted text-xs">{{ r.description }}</div>
        </div>
        <div v-if="busy" class="text-muted p-2">searching…</div>
        <div v-else-if="!results.length" class="text-muted p-2 text-xs">no results yet</div>
      </div>
    </div>
    <div class="w-1/2 flex flex-col">
      <div v-if="sel" class="p-3 flex flex-col gap-2 min-h-0 overflow-auto">
        <div class="font-bold break-all">{{ sel.lib_id }}</div>
        <div class="text-muted text-xs">{{ sel.description }}</div>
        <img :src="symUrl(sel.lib_id)" alt="symbol" class="bg-white rounded-md max-h-[55vh] object-contain self-start" />
        <button class="btn btn-primary self-start" @click="addWish(sel)">+ Add to wishlist</button>
      </div>
      <div v-else class="p-8 text-muted">select a result to preview the symbol</div>
    </div>
  </div>
</template>
