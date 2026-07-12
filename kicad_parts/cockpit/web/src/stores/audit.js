import { defineStore } from 'pinia'
import { getJSON, sendJSON, boardUrl } from '../api'

// On-demand audit: `load` PEEKS at the last result (never spawns kicad-cli); `run` starts
// the ~19s DRC/ERC on a background thread and polls until it's ready.
export const useAudit = defineStore('audit', {
  state: () => ({ bid: null, data: null, error: '', poll: null }),
  getters: {
    verdict: (s) => (['ready', 'stale'].includes(s.data?.status) ? s.data?.verdict || null : null),
    fail: (s) => (s.data?.verdict?.err_checks || 0) > 0,
    running: (s) => s.data?.status === 'running',
    stale: (s) => s.data?.status === 'stale',
    notRun: (s) => !s.data || s.data.status === 'none' || s.data.status === 'error',
  },
  actions: {
    async load(bid) {                          // peek — never triggers a run
      if (!bid) return
      if (bid !== this.bid) this.data = null
      this.bid = bid; this.error = ''
      try {
        this.data = await getJSON(boardUrl(bid, 'audit'))
        clearTimeout(this.poll)
        if (this.data.status === 'running') {
          this.poll = setTimeout(() => { if (this.bid === bid) this.load(bid) }, 2500)
        }
      } catch (e) { this.error = String(e) }
    },
    async run(bid) {                           // explicit: start the background audit
      if (!bid) return
      this.bid = bid; this.error = ''
      try {
        this.data = await sendJSON(boardUrl(bid, 'audit/run'), 'POST', {})
        clearTimeout(this.poll)
        this.poll = setTimeout(() => { if (this.bid === bid) this.load(bid) }, 2000)
      } catch (e) { this.error = String(e) }
    },
  },
})
