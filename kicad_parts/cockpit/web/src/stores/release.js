import { defineStore } from 'pinia'
import { getJSON, sendJSON, boardUrl } from '../api'

// Release readiness gate: `load` peeks at the cached verdict; `check` runs the ERC/DRC/
// layout/BOM readiness pass on a server background thread and polls until it lands.
export const useRelease = defineStore('release', {
  state: () => ({ bid: null, data: null, error: '', poll: null }),
  getters: {
    running: (s) => s.data?.status === 'running',
    checked: (s) => s.data?.status === 'ready',
    notRun: (s) => !s.data || s.data.status === 'none',
  },
  actions: {
    async load(bid) {
      if (!bid) return
      if (bid !== this.bid) this.data = null
      this.bid = bid; this.error = ''
      try {
        this.data = await getJSON(boardUrl(bid, 'release'))
        clearTimeout(this.poll)
        if (this.data.status === 'running') {
          this.poll = setTimeout(() => { if (this.bid === bid) this.load(bid) }, 2500)
        }
      } catch (e) { this.error = String(e) }
    },
    async check(bid) {
      if (!bid) return
      this.bid = bid; this.error = ''
      try {
        this.data = await sendJSON(boardUrl(bid, 'release/check'), 'POST', {})
        clearTimeout(this.poll)
        this.poll = setTimeout(() => { if (this.bid === bid) this.load(bid) }, 2000)
      } catch (e) { this.error = String(e) }
    },
  },
})
