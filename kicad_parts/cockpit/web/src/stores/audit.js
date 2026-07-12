import { defineStore } from 'pinia'
import { getJSON, boardUrl } from '../api'

// Shared so the top-bar verdict pill and the Audit tab use one fetch (server-cached by mtime).
export const useAudit = defineStore('audit', {
  state: () => ({ bid: null, data: null, loading: false, error: '', poll: null }),
  getters: {
    // Only expose a verdict once the (async) audit is ready — while running it's absent.
    verdict: (s) => (s.data?.status === 'running' ? null : s.data?.verdict || null),
    fail: (s) => (s.data?.verdict?.err_checks || 0) > 0,
    running: (s) => s.data?.status === 'running',
  },
  actions: {
    async load(bid, force = false) {
      if (!bid) return
      if (bid !== this.bid) this.data = null   // drop the previous board's audit while the new one runs
      this.bid = bid
      this.loading = true; this.error = ''
      try {
        const d = await getJSON(boardUrl(bid, 'audit' + (force ? '?force=1' : '')))
        this.data = d
        // The audit runs on a background thread — poll until it flips to ready/error.
        clearTimeout(this.poll)
        if (d.status === 'running') {
          this.poll = setTimeout(() => { if (this.bid === bid) this.load(bid) }, 2500)
        }
      } catch (e) { this.error = String(e) } finally { this.loading = false }
    },
  },
})
