import { defineStore } from 'pinia'
import { getJSON, boardUrl } from '../api'

// Shared so the top-bar verdict pill and the Audit tab use one fetch (server-cached by mtime).
export const useAudit = defineStore('audit', {
  state: () => ({ bid: null, data: null, loading: false, error: '' }),
  getters: {
    verdict: (s) => s.data?.verdict || null,
    fail: (s) => (s.data?.verdict?.err_checks || 0) > 0,
  },
  actions: {
    async load(bid, force = false) {
      if (!bid) return
      if (bid !== this.bid) this.data = null   // drop the previous board's audit while the new one runs
      this.loading = true; this.error = ''
      try {
        this.data = await getJSON(boardUrl(bid, 'audit' + (force ? '?force=1' : '')))
        this.bid = bid
      } catch (e) { this.error = String(e) } finally { this.loading = false }
    },
  },
})
