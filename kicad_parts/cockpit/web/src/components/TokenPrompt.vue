<script setup>
import { ref } from 'vue'
import { useAuth } from '../stores/auth'

const auth = useAuth()
const candidate = ref('')

async function submit() {
  if (await auth.save(candidate.value)) candidate.value = ''
}
</script>

<template>
  <div v-if="auth.show" class="fixed inset-0 z-50 flex items-center justify-center bg-black/60" @click.self="auth.show = false">
    <div class="w-[min(440px,92vw)] bg-head border border-line rounded-lg shadow-xl">
      <header class="flex items-center px-4 py-3 border-b border-line">
        <h2 class="font-bold text-[15px] m-0">Mutation token</h2>
        <span class="flex-1"></span>
        <button class="btn" @click="auth.show = false">✕</button>
      </header>
      <div class="p-4 flex flex-col gap-3">
        <p class="text-muted text-xs m-0">
          Changing anything from this dashboard requires the operator token
          (<code>KICAD_COCKPIT_TOKEN</code> on the server). Viewing stays open without it.
        </p>
        <form class="flex gap-2" @submit.prevent="submit">
          <input v-model="candidate" type="password" autocomplete="off" placeholder="paste token"
                 class="flex-1 bg-panel border border-line rounded px-2 py-1 text-fg" autofocus />
          <button class="btn" type="submit" :disabled="auth.checking">
            {{ auth.checking ? 'checking…' : 'Save' }}
          </button>
        </form>
        <p v-if="auth.error" class="text-warn text-xs m-0">{{ auth.error }}</p>
      </div>
    </div>
  </div>
</template>
