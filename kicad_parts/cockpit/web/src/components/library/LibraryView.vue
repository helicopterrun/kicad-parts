<script setup>
import { ref, onMounted, onUnmounted } from 'vue'
import { useLib } from '../../stores/lib'
import SearchView from './SearchView.vue'
import CatalogView from './CatalogView.vue'
import ImportView from './ImportView.vue'
import StandardView from './StandardView.vue'
import ScaffoldView from './ScaffoldView.vue'
import SymbolEditor from './SymbolEditor.vue'
import GitStatus from '../board/GitStatus.vue'

const lib = useLib()
const SUB = [
  { key: 'catalog', label: 'Catalog', comp: CatalogView },
  { key: 'import', label: 'Import', comp: ImportView },
  { key: 'search', label: 'Search', comp: SearchView },
  { key: 'editor', label: 'Editor', comp: SymbolEditor },
  { key: 'scaffold', label: 'Scaffold', comp: ScaffoldView },
  { key: 'standard', label: 'Standard', comp: StandardView },
]
const sub = ref('catalog')
function compFor(k) { return SUB.find((t) => t.key === k).comp }

onMounted(() => { lib.loadCatalog(); lib.open() })
onUnmounted(() => lib.close())
</script>

<template>
  <div class="h-full flex flex-col">
    <nav class="flex items-center gap-x-3 gap-y-2 bg-[#101113] border-b border-line px-2 flex-wrap">
      <div class="flex gap-0.5">
        <button v-for="t in SUB" :key="t.key" @click="sub = t.key"
                class="px-3.5 py-2 font-semibold border-b-2"
                :class="sub === t.key ? 'text-fg border-info' : 'text-muted border-transparent hover:text-fg'">
          {{ t.label }}
        </button>
      </div>
      <span class="flex-1"></span>
      <GitStatus base-url="/api/lib" @pulled="lib.loadCatalog()" @committed="lib.loadCatalog()" />
    </nav>
    <div class="flex-1 min-h-0 overflow-hidden">
      <KeepAlive><component :is="compFor(sub)" /></KeepAlive>
    </div>
  </div>
</template>
